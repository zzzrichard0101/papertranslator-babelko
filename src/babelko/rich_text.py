"""Use plain paragraph translation when PDF font runs split prose punctuation."""
import re
from contextlib import contextmanager
from unittest.mock import patch


STYLE_SPAN = re.compile(r"<style\s+id=['\"]\d+['\"]>(.*?)</style>", re.S)
APOSTROPHE = frozenset({"'", "’", "‘", "`"})


def fragmented_prose(text):
    """Detect repeated apostrophe-only font runs in a substantial paragraph."""
    spans = STYLE_SPAN.findall(text)
    if len(spans) < 10 or len(text) < 400:
        return False
    return sum(part.strip() in APOSTROPHE for part in spans) >= 3


@contextmanager
def flatten_fragmented_styles():
    from babeldoc.format.pdf.document_il.midend.il_translator import ILTranslator

    original = ILTranslator.get_translate_input

    def adapted(self, paragraph, page_font_map, disable_rich_text_translate=None):
        prepared = original(self, paragraph, page_font_map, disable_rich_text_translate)
        if (prepared is not None and not disable_rich_text_translate
                and fragmented_prose(prepared.unicode)):
            # Preserve formula placeholders; only discard fragile font-run tags.
            plain = original(self, paragraph, page_font_map, True)
            if plain is not None:
                return plain
        return prepared

    with patch.object(ILTranslator, 'get_translate_input', adapted):
        yield
