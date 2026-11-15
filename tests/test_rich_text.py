from types import SimpleNamespace

from babelko.rich_text import fragmented_prose, flatten_fragmented_styles


def styled(parts):
    return ''.join(f"<style id='{n * 2 + 1}'>{part}</style>" for n, part in enumerate(parts))


def test_fragmented_apostrophes_trigger_plain_paragraph_translation():
    text = styled(['Long clinical prose ' * 24, '’', 's details ', '’',
                   's work ' * 10, '’', 's art', '2020', ' more text', 'last'])
    assert fragmented_prose(text)
    assert not fragmented_prose(styled(['Long clinical prose ' * 24, '2020',
                                           ' citation', 'more', 'text', 'last',
                                           ' text', 'conclusion', 'other', 'end']))


def test_adapter_preserves_plain_result_and_leaves_normal_styles_alone(monkeypatch):
    from babeldoc.format.pdf.document_il.midend.il_translator import ILTranslator

    rich = styled(['Clinical context ' * 25, '’', 's first', '’',
                   's second', '’', 's third', '2020', ' ending', 'tail'])
    calls = []

    def original(self, paragraph, page_font_map, disable_rich_text_translate=None):
        calls.append(disable_rich_text_translate)
        return SimpleNamespace(unicode='Plain {v1} paragraph' if disable_rich_text_translate else paragraph)

    monkeypatch.setattr(ILTranslator, 'get_translate_input', original)
    with flatten_fragmented_styles():
        assert ILTranslator.get_translate_input(object(), rich, {}, None).unicode == 'Plain {v1} paragraph'
        assert ILTranslator.get_translate_input(object(), 'Ordinary paragraph', {}, None).unicode == 'Ordinary paragraph'
    assert calls == [None, True, None]
