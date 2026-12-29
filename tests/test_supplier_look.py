"""Вид карточки фирмы: включается флагом, со старым видом страница не меняется, филиалу не достаётся."""
import supplier_ui, features


def test_flag_beta_first_and_scoped_css():
    assert features.FEATURES["supplier_look"]["default"] == "beta"
    css = supplier_ui.CSS.split("вид «как во всех разделах»", 1)[1].split("</style>")[0]
    for line in css.splitlines()[1:]:
        for rule in line.strip().split("} "):
            if rule.startswith((".sv", ".sp", ".sx")):
                raise AssertionError("правило без html.sx: " + rule[:60])


def test_both_modals_have_sticky_footer():
    assert supplier_ui.MODALS_HTML.count('class="sx-foot"') == 2
    assert supplier_ui.MODALS_HTML.count('class="sx-body"') == 2
    assert supplier_ui.MODALS_HTML.count("<div") == supplier_ui.MODALS_HTML.count("</div>")
