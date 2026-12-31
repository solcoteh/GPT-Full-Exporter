"""Headless controller tests and Tkinter smoke tests for the Phase 2 GUI."""
from __future__ import annotations

import unittest

from gpt_full_exporter.gui import GuiController, GUI_TEXT
from gpt_full_exporter.selection import SelectionSpec, ViewSpec


SAMPLE_INVENTORY = {
    "source": {"title": "Sample Share", "shareUrl": "https://chatgpt.com/share/11111111-2222-3333-4444-555555555555"},
    "assets": [
        {"assetId": "asset-0001", "category": "uploaded", "kind": "document", "originalName": "report.pdf", "status": "discovered", "sizeDeclared": 123, "references": [{"nodeId": "u1"}]},
        {"assetId": "asset-0002", "category": "web_media", "kind": "image", "variantRole": "full", "originalName": "web.png", "status": "discovered", "sizeDeclared": None, "references": [{"nodeId": "a1"}]},
        {"assetId": "asset-0003", "category": "generated", "kind": "archive", "originalName": "out.zip", "status": "discovered", "sizeDeclared": 99, "references": [{"nodeId": "a1"}]},
    ],
}


class GuiControllerTests(unittest.TestCase):
    def test_english_only_catalog(self):
        c = GuiController()
        self.assertEqual(len(GUI_TEXT), 1)
        self.assertIn("en", GUI_TEXT)
        self.assertIn("Export", c.t("export"))
        self.assertFalse(hasattr(c, "set_locale"))

    def test_scan_inventory_selection_logic(self):
        c = GuiController()
        c.add_scan("https://chatgpt.com/share/11111111-2222-3333-4444-555555555555", SAMPLE_INVENTORY)
        self.assertEqual(c.selected_count(), 3)
        self.assertEqual(c.selection_spec(), SelectionSpec())
        c.set_selected("asset-0002", False)
        spec = c.selection_spec()
        self.assertEqual(spec.include_ids, ("asset-0001", "asset-0003"))
        self.assertEqual(spec.exclude_ids, ())
        c.clear_all()
        spec2 = c.selection_spec()
        self.assertEqual(spec2.include_ids, ())
        self.assertEqual(set(spec2.exclude_ids), {"asset-0001", "asset-0002", "asset-0003"})
        c.select_all(["asset-0001", "asset-0002"])
        self.assertEqual(set(c.selection_spec().include_ids), {"asset-0001", "asset-0002"})
        c.toggle("asset-0002")
        self.assertEqual(c.selected_count(), 1)
        self.assertEqual(c.selected_count_for(0), 1)

    def test_filtering_and_view_spec(self):
        c = GuiController()
        c.add_scan("https://example.invalid", SAMPLE_INVENTORY)
        self.assertEqual([a["assetId"] for a in c.filtered_assets("", "all")], ["asset-0001", "asset-0002", "asset-0003"])
        self.assertEqual([a["assetId"] for a in c.filtered_assets("report", "")], ["asset-0001"])
        self.assertEqual([a["assetId"] for a in c.filtered_assets("", "web_media")], ["asset-0002"])
        self.assertEqual([a["assetId"] for a in c.filtered_assets("", "image")], ["asset-0002"])
        # Unrecognized/other files are grouped under the always-present "Other" option.
        inv = {"source": {"title": "x"}, "assets": SAMPLE_INVENTORY["assets"] + [
            {"assetId": "asset-0004", "category": "uploaded", "kind": "unknown", "originalName": "mystery.exe", "status": "discovered", "sizeDeclared": 10, "references": []},
            {"assetId": "asset-0005", "category": "other", "kind": "other", "originalName": "blob.bin", "status": "discovered", "sizeDeclared": None, "references": []},
        ]}
        c.add_scan("https://example.invalid/2", inv)
        c.active_index = 1
        self.assertEqual([a["assetId"] for a in c.filtered_assets("", "Other")], ["asset-0004", "asset-0005"])
        self.assertIn("Other", c.categories())
        self.assertEqual(set(c.categories()), {"Other", "uploaded", "web_media", "generated", "document", "image", "archive"})
        v = c.view_spec("u1, alt1", "a2")
        self.assertEqual(v, ViewSpec(include_nodes=("u1", "alt1"), exclude_nodes=("a2",)))

    def test_build_config_socks5_only_and_extract_flags(self):
        c = GuiController()
        cfg = c.build_config(output_root="out", proxy_host="127.0.0.1", proxy_port="10808", ocr=True, formats=["json", "md"])
        self.assertEqual(cfg.proxy, "socks5h://127.0.0.1:10808")
        self.assertTrue(cfg.extract_contents)
        self.assertTrue(cfg.ocr_enabled)
        self.assertFalse(cfg.transcribe_media)
        cfg2 = c.build_config(output_root="out", proxy_host="", proxy_port="")
        self.assertIsNone(cfg2.proxy)
        for host, port in (("127.0.0.1", ""), ("", "10808"), ("http://127.0.0.1", "10808"), ("127.0.0.1", "70000"), ("127.0.0.1", "abc")):
            with self.subTest(host=host, port=port):
                with self.assertRaises(ValueError):
                    c.build_config(output_root="out", proxy_host=host, proxy_port=port)
        with self.assertRaises(ValueError):
            c.build_config(output_root="out", formats=[])

    def test_tk_app_smoke(self):
        try:
            import customtkinter as ctk
        except Exception:
            self.skipTest("customtkinter not installed (install .[gui])")
        try:
            root = ctk.CTk()
        except Exception as exc:
            self.skipTest(f"no display: {exc}")
        try:
            root.withdraw()
            from gpt_full_exporter.gui import ExporterApp
            c = GuiController()
            app = ExporterApp(root, c, initial_output="exports")
            c.add_scan(SAMPLE_INVENTORY["source"]["shareUrl"], SAMPLE_INVENTORY)
            app._update_share_combo()
            app._refresh_tree()
            root.update_idletasks()
            self.assertEqual(len(app.tree.get_children()), 3)
            # Toggle via controller and refresh
            c.set_selected("asset-0002", False)
            app._refresh_tree()
            root.update_idletasks()
            vals = app.tree.item("asset-0002", "values")
            self.assertEqual(vals[0], "☐")
            vals1 = app.tree.item("asset-0001", "values")
            self.assertEqual(vals1[0], "☑")
            # English-only UI: no locale switcher widget.
            self.assertFalse(hasattr(app, "locale_seg"))
            self.assertIn("Export", app.export_btn.cget("text"))
            root.destroy()
        finally:
            try:
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
