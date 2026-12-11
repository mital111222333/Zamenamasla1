"""Табло у входа и кнопка сканера в «Замене» работают на ОДНОМ движке
(PLATE_ENGINE_JS): улучшение одного сразу попадает в другой."""
import display
import panel_template as pt
import webapp


def test_engine_injected_in_both_scanners():
    for fn in ("plateDetWorker", "plateDetFrame", "plateDetBoxes", "plateCropTensor", "plateSquareAround"):
        assert "function " + fn in pt.PLATE_DECODE_JS
        assert "function " + fn in display.SCANNER_PAGE
        assert "function " + fn in webapp.PLATE_SCAN_HTML
    # старых копий потока «искателя» больше нет
    assert "PS_DET_WORKER" not in webapp.PLATE_SCAN_HTML
    assert "DET_WORKER = `" not in display.SCANNER_PAGE.replace("PLATE_DET_WORKER_SRC = `", "")
    # Jinja не должна спотыкаться о JS движка
    for bad in ("{{", "{%", "{#"):
        assert bad not in pt.PLATE_ENGINE_JS


def test_display_scanner_uses_loupe_and_fusion():
    page = display.SCANNER_PAGE
    assert "zoneTiles(" in page and "detRegion(" in page      # «лупа» по зоне
    assert "fuseAdd(" in page and "candidates:" in page        # итог по кадрам + запасные прочтения
    assert "if (S.det) return null" not in page                # зона читается всегда
