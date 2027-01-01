"""DA recommendation, transport binding and read-only detection using fixtures."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from pro3 import agents, catalog, preloaders, stock
from pro3.agents import Hint
from mtkclient.config.brom_config import hwconfig, DAmodes


class Agents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = catalog.local()
        cls.by_id = {p["id"]: p for p in cls.rows}
        cls.platform = cls.by_id["mt6765"]
        cls.model = cls.by_id["redmi-9a"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hint = Hint("MT6765", "DANDELION", "Scatter")
        self.base = dict(action="service", op="layout", speed="auto", agent_mode="auto")
        self.chips = agents.platforms("MT6765/MT8768t")

    def options(self, selection, hint=None, *files):
        return agents.selected_options(selection, self.rows, hint or Hint(), *files)

    def prepare(self, options, **kwargs):
        return agents.prepare_agent(options, self.root, None, lambda *_: None, **kwargs)

    def test_signed_inventory_and_alias_coverage(self):
        self.assertEqual(len(self.rows), 79)
        self.assertEqual(len({agents.same_files(p) for p in self.rows}), 3)
        self.assertEqual(self.chips, ("MT6765", "MT8768T"))
        self.assertEqual(agents.platforms("MT6755/MT6750/M/T/S"), ("MT6755", "MT6750"))
        self.assertEqual(agents.platforms("MT6880/MT6890 Modem"), ("MT6880", "MT6890"))
        seen = set()
        for chip in hwconfig.values():
            chips = agents.platforms(chip.name or "")
            available = [p for p in self.rows if p["platform"] in chips]
            if not available:
                continue
            choice = agents.recommend(self.rows, hardware=chips)
            self.assertEqual(choice.scope, "chip", chips)
            self.assertFalse(choice.profile["projects"], chips)
            self.assertTrue(all(agents.same_files(p) == agents.same_files(choice.profile) for p in available))
            seen.update(p["id"] for p in available)
        self.assertEqual(set(self.by_id), seen)

    def test_known_scatter_and_emi_model(self):
        expected = agents.recommend(self.rows, self.hint)
        self.assertEqual(expected.scope, "project")
        self.assertEqual(expected.profile, self.model)
        profile = next(p for p in preloaders.profiles() if p.code == "dandelion" and p.chip == "MT6765")
        self.assertEqual(agents.recommend(self.rows, Hint.from_memory(profile)).profile, self.model)
        for row in self.rows:
            for project in row["projects"]:
                choice = agents.recommend(self.rows, Hint(row["platform"], project))
                self.assertEqual(choice.scope, "project")
                self.assertEqual(agents.same_files(choice.profile), agents.same_files(row))

    def test_no_model_guess_from_same_chip_or_partial_name(self):
        for value in ("dandel", "other", "", "dandelion_plus"):
            choice = agents.recommend(self.rows, Hint("MT6765", value))
            self.assertEqual(choice.scope, "chip")
            self.assertEqual(choice.profile, self.platform)
        self.assertEqual(agents.recommend(self.rows).scope, "pending")
        self.assertEqual(agents.recommend(self.rows, Hint("", "mer")).scope, "pending")
        self.assertEqual(agents.recommend(self.rows, hardware=self.chips).profile, self.platform)
        self.assertEqual(agents.recommend(self.rows, self.hint, ("MT6789",)).scope, "conflict")
        with self.assertRaises(ValueError):
            self.options("auto", Hint("MT9999"))

    def test_ambiguity_by_data_does_not_guess_even_with_tested_label(self):
        other = deepcopy(self.model)
        other.update(id="new-model", tested=True, auth={"size": 1, "sha256": "1"*64})
        for rows in ([self.model, other], [other, self.model]):
            match = agents.recommend(rows, self.hint)
            self.assertEqual(match.scope, "ambiguous")
            self.assertEqual(len(match.candidates), 2)
            with self.assertRaises(ValueError):
                agents.selected_options("auto", rows, self.hint)
        with self.assertRaises(ValueError):
            agents.selected_options(other, [other], Hint("MT6765"))
        with self.assertRaises(ValueError):
            agents.selected_options(other, [other], Hint("MT6765", "DIFFERENT"))
        self.assertEqual(agents.selected_options(other, [other], self.hint)["profile"], other)
        self.assertEqual(agents.recommend([other, self.platform], hardware=self.chips).scope, "ambiguous")

    def test_catalog_update_requires_explicit_choice(self):
        alt = deepcopy(self.platform)
        alt.update(id="other", bundled="")
        alt["da"]["sha256"] = "2"*64
        opts = agents.selected_options("auto", self.rows+[alt], Hint())
        self.assertIn("MT6765", opts["blocked_chips"])
        with self.assertRaises(ValueError):
            agents.bind_hardware(Mock(), Mock(), self.prepare(opts), self.chips)
        with self.assertRaises(ValueError):
            self.options("missing")
        spec = self.prepare(self.options("auto"))
        spec["allowed_agents"] = {"MT6765": "3"*64}
        with self.assertRaisesRegex(ValueError, "каталог отличается"):
            agents.bind_hardware(Mock(), Mock(), spec, self.chips)

    def test_prepared_with_or_without_hint(self):
        unbound = self.prepare(self.options("auto"))
        self.assertEqual((unbound["agent_mode"], unbound["da"], unbound["auth"]), ("auto", "", ""))
        for selected in ("auto", self.model):
            spec = self.prepare(self.options(selected, self.hint))
            self.assertEqual(spec["platform"], "MT6765")
            self.assertEqual(Path(spec["da"]).name, self.model["bundled"])
            self.assertEqual(spec["da_sha"], self.model["da"]["sha256"])
            self.assertFalse(spec["auth"])
            stock.validate_files({**self.base, **spec})
        with self.assertRaises(ValueError):
            self.options(self.model, Hint("MT6768"))
        with self.assertRaises(ValueError):
            self.options(self.model, Hint("MT6765", "angelica"))
        universal = self.prepare(self.options("universal"))
        self.assertFalse(universal["da"] or universal["auth"])
        self.assertEqual(universal["agent_mode"], "universal")

    def test_shared_local_package_requires_current_membership(self):
        path = catalog.resources() / "mtkclient/Loader" / self.platform["bundled"]
        auth = self.root / "sample.auth"
        auth.write_bytes(b"fixture")
        candidate = catalog.PackageAgent(path, auth, self.platform["da"]["sha256"], stock.identity(auth, 16))
        opt = self.options(candidate)
        with self.assertRaises(ValueError):
            self.prepare(opt)
        extra = dict(packages=(candidate,), package_platform="MT6765")
        spec = self.prepare(opt, **extra)
        self.assertEqual(spec["auth"], str(auth))
        with self.assertRaises(ValueError):
            self.prepare({**opt, "da": str(path)}, **extra)
        with self.assertRaises(ValueError):
            self.prepare({**opt, "hint": Hint("MT6789")}, **extra)
        auth.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.prepare(opt, **extra)

    def test_custom_path_only_used_for_manual_and_auth_pinned(self):
        path = str(catalog.resources() / "mtkclient/Loader" / self.platform["bundled"])
        auth = self.root / "fixture.auth"
        auth.write_bytes(b"test")
        with self.assertRaises(ValueError):
            self.options("manual")
        spec = self.prepare(self.options("manual", None, path, str(auth)))
        self.assertEqual(spec["da"], path)
        self.assertEqual(spec["auth_sha"], stock.identity(auth, 256))
        auth.write_bytes(b"different")
        with self.assertRaises(ValueError):
            stock.validate_files({**self.base, **spec})
        spec = self.prepare(self.options("auto", None, path, str(auth)))
        self.assertFalse(spec["da"] or spec["auth"])

    def test_identification_only_handshake_and_hwcode(self):
        cfg = SimpleNamespace()
        mtk = Mock()
        mtk.port.handshake.return_value = True
        mtk.preloader.get_hwcode.return_value = (0x766, 0)
        with patch("mtkclient.config.mtk_config.MtkConfig", return_value=cfg), \
             patch("mtkclient.Library.mtk_class.Mtk", return_value=mtk), patch("pro3.stock.output") as log, \
             patch("pro3.stock.check_cancelled"):
            stock.worker({"action": "detect"})
            log.assert_any_call("detected", name=hwconfig[0x766].name, hw="0x766")
            mtk.port.close.assert_called_once_with()
            mtk.preloader.init.assert_not_called()
            mtk.preloader.send_auth.assert_not_called()
            mtk.daloader.da.upload_da.assert_not_called()
            self.assertFalse(mtk.daloader.mock_calls)
            self.assertTrue(cfg.stock)
            self.assertFalse(cfg.auth or cfg.loader)
            with self.assertRaises(ValueError):
                stock.worker({"action": "detect", "da": "demo"})
            mtk.preloader.get_hwcode.return_value = (0xffff, 0)
            with self.assertRaises(ValueError):
                stock.worker({"action": "detect"})
            mtk.preloader.get_hwcode.side_effect = IndexError
            with self.assertRaises(ValueError):
                stock.worker({"action": "detect"})
            self.assertEqual(mtk.port.close.call_count, 3)

    def test_actual_daconfig_files_no_transport(self):
        from mtkclient.config.mtk_config import MtkConfig
        from mtkclient.Library.Partitions.gpt import GptSettings
        import logging
        for hw in (0x766, 0x707, 0x1208, 0x633):
            chip = hwconfig[hw]
            cfg = MtkConfig(loglevel=logging.ERROR, gui=None, guiprogress=None)
            cfg.gpt_settings = GptSettings(0, 0, 0)
            cfg.stock, cfg.generatekeys, cfg.internal_flash = True, False, False
            cfg.chipconfig, cfg.hwcode, cfg.hwver, cfg.swver = deepcopy(chip), hw, 0, 0
            mtk = Mock(config=cfg)
            chips = agents.platforms(chip.name)
            agents.bind_hardware(cfg, mtk, self.base, chips)
            selected = mtk.daloader.daconfig.setup()
            self.assertIsNotNone(selected, chips)
            self.assertEqual(Path(selected.loader).name, agents.recommend(self.rows, hardware=chips).profile["bundled"])
            self.assertFalse(mtk.port.usbwrite.called or mtk.port.usbread.called)

    def test_device_mismatch_is_stopped_before_auth(self):
        spec = self.prepare(self.options(self.model))
        cfg = SimpleNamespace(chipconfig=hwconfig[0x1208], hwcode=0x1208, is_brom=True, target_config={})
        with self.assertRaisesRegex(ValueError, "Профиль DA"):
            stock.verify_chip(cfg, spec)
        with self.assertRaisesRegex(ValueError, "Агент не содержит"):
            stock.verify_chip(cfg, {**spec, "platform": ""})

    def test_automatic_service_worker_blocks_wrong_chip_and_enforces_oem(self):
        for security in ({"sla": True}, {"daa": True}, {}):
            chip = hwconfig[0x766]
            cfg = SimpleNamespace(chipconfig=chip, hwcode=0x766, target_config=security, is_brom=True, preloader=None)
            mtk = Mock()
            loader = mtk.daloader
            loader.flashmode = DAmodes.XFLASH
            loader.da.upload_da.return_value = True
            dc = Mock(loader="MTK_DA_V5.bin")
            dc.storage.flashtype = "emmc"
            mtk.preloader.init.return_value = True
            with patch("mtkclient.config.mtk_config.MtkConfig", return_value=cfg), \
                 patch("mtkclient.Library.mtk_class.Mtk", return_value=mtk), patch("pro3.stock.output") as log, \
                 patch("pro3.stock.check_cancelled"), patch("pro3.stock.Device"), \
                 patch("mtkclient.Library.DA.daconfig.DAconfig", return_value=dc) as init:
                if security:
                    with self.assertRaises(ValueError):
                        stock.connect(None, self.base)
                    init.assert_not_called()
                    loader.da.upload_da.assert_not_called()
                else:
                    stock.connect(None, self.base)
                    self.assertTrue(cfg.loader.endswith("MTK_DA_V5.bin"))
                    loader.da.upload_da.assert_called_once()
                    self.assertTrue(any(c.args == ("agent",) and c.kwargs["mode"] == "auto" for c in log.call_args_list))
                loader.writeflash.assert_not_called()


if __name__ == "__main__":
    unittest.main()
