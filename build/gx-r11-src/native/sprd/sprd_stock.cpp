// MTKClient Pro 3 / Unisoc stock image writer. Uses the public Apache-2.0
// UniFlash-Core API. Only ordinary named writes from an extracted PAC.
// No interpreter, raw addresses for storage, formatting, NV or partition edits.
#include <uniflash/session/connection.h>
#include <uniflash/session/operations.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <thread>

using namespace uniflash;
using namespace std::chrono_literals;
namespace fs = std::filesystem;
using session::Operations;
using device::SprdDevice;
using device::Stage;
namespace {
constexpr uint16_t vendors[]{0x1782};
void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
template<typename... T> void event(T... fields) {
    std::cout << "\n@SPRD";
    ((std::cout << ' ' << fields), ...);
    std::cout << std::endl;
}
void checked(std::errc code, const std::string& where) {
    throw std::runtime_error(where + " #" + std::to_string(int(code)));
}
template<class T> void expect(const std::expected<T,std::errc>& r, const std::string& where) {
    if(!r) checked(r.error(),where);
}
uint64_t number(std::string_view s) {
    uint64_t v=0;
    auto [e,c]=std::from_chars(s.data(),s.data()+s.size(),v);
    require(c==std::errc{} && e==s.data()+s.size(), "number");
    return v;
}
bool writable(std::string name) {
    if(name.ends_with("_a")||name.ends_with("_b")) name.resize(name.size()-2);
    static const std::set<std::string> ordinary{
        "boot","recovery","init_boot","vendor_boot","vendor_kernel_boot","dtbo","dtb","logo","boot_logo",
        "super","system","system_ext","vendor","odm","product","vendor_dlkm","system_dlkm","odm_dlkm",
        "vbmeta","vbmeta_vendor","vbmeta_system","vbmeta_product","vbmeta_odm","cache","userdata",
        "l_modem","l_dsp","l_gdsp","l_ldsp","l_agdsp","wcnmodem","gnssmodem","modem"
    };
    return ordinary.contains(name);
}
struct Item {
    std::string name;
    uint64_t capacity;
    std::string path;
};
std::vector<uint8_t> loader(const char* name, uint64_t address) {
    require(fs::is_regular_file(name) && !fs::is_symlink(name),"loader-missing");
    auto size=fs::file_size(name);
    require(size>=8 && size<=16*1024*1024 && address>0 && address<=(1ull<<32)-size, "loader-bounds");
    std::vector<uint8_t> data(static_cast<size_t>(size));
    std::ifstream in(name,std::ios::binary);
    require(bool(in.read(reinterpret_cast<char*>(data.data()),data.size())), "loader-read");
    return data;
}
std::expected<void,std::errc> sync1(SprdDevice& device,std::stop_token stop) {
    return device.handshake_fdl1(stop);
}
std::expected<void,std::errc> sync2(SprdDevice& device,std::stop_token stop) {
    return device.resync_fdl2(20s,stop);
}
std::string plain(std::string s) {
    if(s.size()>72) s.resize(72);
    for(char& c:s) if(c<32 || c>126 || c=='@') c='?';
    return s;
}
int run(int argc,char** argv,std::stop_token stop) {
    require(argc>=2,"arguments");
    std::string op=argv[1];
    if(op=="--version") {
        event("ENGINE","stock-2","UniFlash-Core","1c2f23e");
        return 0;
    }
    const bool offline=op=="--check";
    const bool probe=op=="--probe";
    const bool inspect=op=="--info";
    require(op=="--run" || offline || probe || inspect || op=="--bus", "mode");
    if(inspect) require(argc==6, "info-arguments");
    if(probe) require(argc==4, "probe-arguments");
    std::optional<SprdDevice> device;
    std::vector<uint8_t> identity;
    if(!offline) {
        auto records=transport::UsbContext::instance().find_devices(vendors);
        expect(records,"usb-list");
        if(op=="--bus") {
            for(const auto& r:*records) event("PORT",plain(r.port_name),r.vid,r.pid);
            return 0;
        }
        require(argc>=4,"port-required");
        const auto pid=number(argv[3]);
        require(pid==0x4d00 || pid==0x4d02 || pid==0x5d29,"wrong-port");
        auto wanted=[&](auto& r){return r.vid==vendors[0] && r.pid==pid && r.port_name==argv[2];};
        require(std::count_if(records->begin(),records->end(),wanted)==1, "wrong-port");
        const auto& usb=*std::find_if(records->begin(),records->end(),wanted);
        identity=usb.port_path;
        auto initial=session::Connection::open(usb,stop);
        expect(initial,"connect");
        device.emplace(std::move(*initial));
        const auto& info=device->info();
        event("DEVICE",device::stage_display_name(info.stage),plain(info.chip.version));
        if(probe) return 0;
        require(info.stage==Stage::BootRom && !info.is_sprd4,"reconnect-in-download-mode");
    }
    require(inspect || (argc>=8 && (argc-6)%2==0 && argc<=134),"plan-length");
    std::vector<Item> items;
    std::set<std::string> unique;
    std::vector<device::PartitionInfo> capacities;
    for(int i=6;i<argc;i+=2) {
        std::string target=argv[i];
        require(writable(target) && unique.insert(target).second, "unsupported-target");
        auto bytes=number(argv[i+1]);
        auto path=std::to_string(items.size())+".img";
        require(fs::is_regular_file(path) && !fs::is_symlink(path) && fs::file_size(path)>0,"missing-image");
        items.push_back({target,bytes,path});
        if(offline) capacities.push_back({target,bytes});
    }
    if(!offline) {
        auto a=number(argv[4]), b=number(argv[5]);
        auto one=loader("fdl1.bin",a), two=loader("fdl2.bin",b);
        auto finish=[&](session::AdoptDevice sync,const char* name) {
            auto result=sync(*device,stop);
            if(result) return;
            if(stop.stop_requested() || identity.empty() ||
                (result.error()!=std::errc::no_such_device && !device->link_dead()))
                checked(result.error(),name);
            // Reattach only to the same physical bus location, never replay a loader.
            device.reset();
            auto next=session::Connection::reopen(vendors,identity,sync,45s,stop);
            expect(next,name);
            device.emplace(std::move(*next));
        };
        event("LOAD","FDL1");
        expect(device->upload_fdl1(one,static_cast<uint32_t>(a),stop),"FDL1");
        finish(sync1,"FDL1-handshake");
        require(device->info().stage==Stage::Fdl1,"FDL1-state");
        event("LOAD","FDL2");
        expect(device->upload_fdl2(two,static_cast<uint32_t>(b),stop),"FDL2");
        finish(sync2,"FDL2-handshake");
        require(device->info().stage==Stage::Fdl2,"FDL2-state");
        if(inspect) {
            // Extended information is optional. Do not output device identifiers.
            if(auto chip=device->read_chip_info(stop,true))
                event("CHIP",chip->chip_type,chip->ddr_mb,chip->emmc_mb,plain(chip->version));
        } else if(auto size=device->read_flash_type(stop)) {
            const auto& chip=device->info().chip;
            event("CHIP",chip.chip_type,size->first,size->second,plain(chip.version));
        }
        auto parts=device->list_partitions(stop,false);
        expect(parts,"partition-table");
        capacities=std::move(*parts);
        if(inspect) {
            std::set<std::string> seen;
            for(const auto& part:capacities) {
                if(part.hw_boot || part.unverified || part.address_only || !part.size || part.name.empty()) continue;
                if(part.name.size()>64 || part.name.find_first_not_of(
                    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")!=std::string::npos) continue;
                require(seen.insert(part.name).second, "duplicate-partition");
                event("PART",part.name,part.size);
            }
            require(!seen.empty(),"partition-table");
            event("INFO",seen.size());
            return 0;
        }
    }
    std::vector<session::FlashPlan> plans;
    for(const auto& item:items) {
        require(std::count_if(capacities.begin(),capacities.end(),[&](auto& p){return p.name==item.name;})==1, "partition-not-found");
        auto current=Operations::find_partition(capacities,item.name);
        require(current && current->name==item.name && !current->hw_boot && !current->unverified &&
            !current->address_only && current->size>0,"unsafe-partition");
        require(!item.capacity || current->size==item.capacity,"layout-mismatch");
        auto plan=Operations::prepare_write(item.name,item.path,capacities,stop);
        if(!plan) checked(plan.error().code,"prepare-"+item.name);
        require(plan->entries().size()==1 && !plan->requires_recovery() && plan->bytes()>0 &&
                plan->bytes()<=current->size, "invalid-size");
        event("PLAN",item.name,plan->bytes(),current->size);
        plans.push_back(std::move(*plan));
    }
    if(offline) {event("CHECKED",items.size());return 0;}
    event("CONFIRM",items.size());
    std::string answer;
    if(!std::getline(std::cin,answer) || answer!="write" || stop.stop_requested()) return 130;
    for(size_t i=0;i<plans.size();++i) {
        if(stop.stop_requested()) return 130;
        const auto& name=items[i].name;
        event("BEGIN",name);
        std::chrono::steady_clock::time_point last{};
        auto result=Operations::execute(*device,plans[i],stop,[&](const session::OperationProgress& p){
            auto now=std::chrono::steady_clock::now();
            if(p.step==session::OperationStep::Write && p.total && (now-last>=125ms || p.completed==p.total)) {
                last=now;
                event("WRITE",name,p.completed,p.total);
            }
        });
        if(!result) checked(result.error().code,"write-"+name);
        event("ACK",name);
    }
    event("COMPLETE",items.size());
    return 0;
}
}
int main(int argc,char** argv) {
    try {
        std::stop_source source;
        std::jthread watch([&](std::stop_token stopped) {
            while(!stopped.stop_requested()) {
                std::error_code err;
                if(fs::is_regular_file("cancel.request",err)) {source.request_stop();break;}
                std::this_thread::sleep_for(90ms);
            }
        });
        return run(argc,argv,source.get_token());
    } catch(const std::exception& e) {
        event("ERROR",plain(e.what()));
        return 2;
    }
}
