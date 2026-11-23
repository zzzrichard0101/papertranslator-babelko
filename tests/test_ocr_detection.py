from types import SimpleNamespace
import pymupdf as fitz
from babelko.ocr import needs_ocr


def page(text,boxes):
    def get_text(kind='text'):
        if kind=='dict':return dict(blocks=[dict(lines=[dict(spans=[dict(text=text,alpha=255)])])])
        return text
    return SimpleNamespace(rect=fitz.Rect(0,0,600,800),get_text=get_text,get_image_info=lambda:[dict(bbox=b) for b in boxes])


def test_fragmented_existing_ocr_is_recognized_but_normal_native_text_is_preserved():
    full=[(0,0,600,800)]
    assert needs_ocr(page('This is a page. '+'t h e E a r t h a n d t h i s '*12,full),'auto')
    assert not needs_ocr(page('This is a normal searchable paragraph with useful words. '*12,full),'auto')
    assert not needs_ocr(page('t h e E a r t h '*12,full),'off')


def test_duplicate_small_images_do_not_count_as_a_full_page_scan():
    assert not needs_ocr(page('',[(0,0,100,100)]*60),'auto')
    assert needs_ocr(page('',[(0,0,600,800)]),'auto')


def test_searchable_scan_with_invisible_ocr_is_reprocessed_and_reported(tmp_path):
    from babelko.validation import inspect_output
    from babelko.pipeline import input_needs_ocr_upgrade
    import shutil
    with fitz.open() as rendered:
        page=rendered.new_page(width=400,height=500)
        for n in range(6):page.insert_text((30,60+n*30),'Printed English words remain visible in this scan.',fontsize=11)
        pixels=page.get_pixmap()
    source=tmp_path/'Original.pdf';output=tmp_path/'Korean.pdf'
    with fitz.open() as doc:
        page=doc.new_page(width=400,height=500);page.insert_image(page.rect,pixmap=pixels)
        for n in range(6):page.insert_text((30,60+n*30),'Printed English words remain visible in this scan.',fill_opacity=0)
        assert needs_ocr(page,'auto')
        doc.save(source)
    shutil.copyfile(source,tmp_path/'Input.pdf')
    assert input_needs_ocr_upgrade(tmp_path,dict(selected=[0],ocr_pages=[],ocr='auto'))
    assert not input_needs_ocr_upgrade(tmp_path,dict(selected=[0],ocr_pages=[0],ocr='auto'))
    with fitz.open() as doc:
        page=doc.new_page(width=400,height=500);page.insert_image(page.rect,pixmap=pixels)
        for n in range(6):page.insert_text((30,60+n*30),'영어 원문을 번역했지만 글자가 투명하여 보이지 않습니다.',fill_opacity=0)
        doc.save(output)
    report=inspect_output(output,[0],source_path=source)
    assert any(issue['code']=='translated_text_invisible' and issue['source_pages']==[1]
               for issue in report['issues'])
