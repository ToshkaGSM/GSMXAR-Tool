"""Create the reviewable, stock-only vendor tree for the Windows distribution.

Build this separately from the upstream CLI. An allowlist, not collect_all,
determines modules. Fail closed if a selected file still imports privileged
extensions. The original CLI project is never patched by this tool.
"""
from pathlib import Path
import ast
import re

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "v3-ship" / "src"
FILES = """
config/brom_config config/mtk_config config/payloads config/usb_ids
Library/Port Library/mtk_class Library/mtk_preloader Library/settings Library/error
Library/gui_utils Library/utils Library/thread_handling Library/partition Library/realtime
Library/Connection/usblib Library/Connection/devicehandler Library/Connection/seriallib
Library/Partitions/__init__ Library/Partitions/gpt Library/Partitions/mbr Library/Partitions/bpi
Library/Partitions/pmt
Library/DA/mtk_daloader Library/DA/daconfig Library/DA/storage
Library/DA/legacy/dalegacy_flash_param
Library/DA/xflash/xflash_lib Library/DA/xflash/xflash_flash_param Library/DA/xflash/xflash_param
Library/DA/xmlflash/xml_lib Library/DA/xmlflash/xml_cmd Library/DA/xmlflash/xml_param
""".split()
DA = {"DAXML","DAXFlash"}
DROPPED = (".Exploit", ".Auth.", ".extension.", ".pltools", ".Hardware.", ".dalegacy_lib", ".mtk_da_handler")
COMMENT = """# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
"""
def denial():
    return ast.parse("raise RuntimeError('Требуется заводская авторизация производителя.')").body


class StockOnly(ast.NodeTransformer):
    cls = method = ""

    def visit_ImportFrom(self, node):
        if any(s in (node.module or "") for s in DROPPED):
            return None
        return node

    def visit_ClassDef(self, node):
        prev, self.cls = self.cls, node.name
        self.generic_visit(node)
        self.cls = prev
        return node

    def visit_FunctionDef(self, node):
        prev, self.method = self.method, node.name
        try:
            if not self.cls and node.name == "main":
                return None
            if self.cls in ("MTKFileHandler","RealTimeHandler") and node.name in ("read_rpmb","generate_keys"):
                return None
            if self.cls == "Mtk" and node.name not in {"__init__", "setup"}:
                return None
            if self.cls == "DAloader" and node.name not in {
                    "__init__","set_da","partition_table_category","get_gpt","shutdown",
                    "writeflash","readflash","formatflash"}:
                return None
            if self.cls == "Preloader" and node.name in {
                    "dump_internal_flash","reset_to_brom","jump_bl","jump_to_partition",
                    "send_partition_data","brom_register_access","jump_da64","writemem"}:
                return None
            if self.cls in DA and node.name in {"patch_da","handle_allinone_signature","set_remote_sec_policy",
                                                "write_register","read_efuse","read_register"}:
                return None
            if node.name == "handle_sla":
                node.body = denial()
                return node
            if self.cls in DA and node.name == "__init__":
                nodes = []
                for item in node.body:
                    if isinstance(item,ast.If) and ast.unparse(item.test)=="self.generatekeys":
                        break
                    nodes.append(item)
                node.body = nodes + ast.parse("if not self.config.stock or self.generatekeys: raise RuntimeError('Stock only')").body
            if self.cls=="DAXML" and node.name=="upload_da":
                node.body = ast.parse("""
if not self.config.stock or self.mtk.daloader.patch or not self.upload_da1():
    return False
if not self.boot_to(self.daconfig.da_loader.region[2].m_start_addr, self.daconfig.da2):
    return False
self.setup_hw_init()
self.change_usb_speed()
if self.check_sla() is not False:
    raise RuntimeError('Требуется авторизация производителя.')
self.reinit(True)
return True
""").body
            if self.cls=="Mtk" and node.name=="__init__":
                node.body[:0] = ast.parse("if not config.stock or config.generatekeys: raise RuntimeError('Stock only')").body
            return self.generic_visit(node)
        finally:
            self.method = prev

    def visit_Assign(self,node):
        if self.cls=="MTKFileHandler" and ast.unparse(node.targets[0])=="self.da_handler":
            return None
        if self.cls=="DAloader" and isinstance(node.value,ast.Call) and ast.unparse(node.value.func).endswith("Ext"):
            return None
        return self.generic_visit(node)

    def visit_If(self,node):
        expr = ast.unparse(node.test)
        if "__name__" in expr:
            return None
        if self.cls=="DAloader" and self.method=="set_da" and expr=="self.flashmode == DAmodes.LEGACY":
            node.body = ast.parse("raise RuntimeError('Legacy DA is unsupported in this build')").body
        if self.cls in DA and self.method=="upload_da1" and expr.startswith("self.mtk.daloader.patch or"):
            # Never include code that changes a loader. Only the original bytes are sent.
            return ast.parse("if self.mtk.daloader.patch or not self.config.stock: raise RuntimeError('Stock only')").body + node.orelse
        if self.cls=="DAXFlash" and self.method=="upload_da":
            if expr in ("not self.mtk.daloader.patch","self.mtk.daloader.patch",
                        "daextdata is not None") or "not self.mtk.config.stock" in expr:
                return None
            if expr=="sla_enabled":
                return ast.parse("if sla_enabled != 0: raise RuntimeError('Нужен подтверждённый режим DA без SLA.')").body
        return self.generic_visit(node)


def subset(file):
    inp = ROOT / "mtkclient" / (file+".py")
    raw = inp.read_text("utf-8-sig")
    tree = StockOnly().visit(ast.parse(raw))
    source = COMMENT + ast.unparse(tree) + "\n"
    if re.search(r"\.Exploit\.|\.Auth\.sla|\.extension\.|generate_.*sla|patch_da\w*\(|\b(?:Heapbait|Carbonara|PLTools|XFlashExt|XmlFlashExt|LegacyExt|XCmd)\b",source):
        raise ValueError(f"Unexpected extension in {file}")
    compile(source,str(inp),"exec")
    return source


def write(folder, name, data):
    dest = folder/name
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.is_symlink() or not dest.resolve().is_relative_to(OUT.resolve()):
        raise RuntimeError("Bad output path")
    dest.write_bytes(data)


def make():
    assert OUT.resolve() == OUT and OUT.is_relative_to(ROOT/"build")
    for package in ("", "Library","Library/Connection","Library/DA","Library/DA/xflash","Library/DA/xmlflash",
                    "Library/DA/legacy","config"):
        write(OUT/"mtkclient", Path(package)/"__init__.py",b"")
    for file in FILES:
        write(OUT/"mtkclient", file+".py", subset(file).encode())
    packages = ["mtk_pro_tool.py","spft_tools.py","auth_guard.py","fastboot_tools.py","pro_ui.py","chipset_db.py",
                "server/__init__.py","server/guard_protocol.py","server/guard_public.py"]
    packages += [str(p.relative_to(ROOT)) for p in (ROOT/"pro3").glob("*.py")]
    for item in packages:
        write(OUT,item,(ROOT/item).read_bytes())
    print(f"Prepared {len(FILES)} stock transport modules and {len(packages)} client modules")


if __name__=="__main__":
    make()
