import re
import pymupdf as fitz


def repeated_top_text(spans,page_height):
    """Find an accidentally doubled long running header in rendered text."""
    limit=min(60,page_height*.07)
    top=re.sub(r'\s+','', ''.join(s['text'] for s in spans if s['bbox'][1]<limit))
    return len(top)>=90 and top.count(top[:45])>=2


def inspect_output(path,selected,extracted_pages=None,source_path=None):
    issues=[];pages=[]
    inherited=[];scan_sources=[]
    if source_path is not None:
        from .ocr import image_coverage
        with fitz.open(source_path) as source:
            for source_index in selected:
                source_page=source[source_index]
                source_text=source_page.get_text(textpage=source_page.get_textpage(flags=fitz.TEXTFLAGS_TEXT))
                inherited.append(source_text.count('\ufffd'))
                scan_sources.append((image_coverage(source_page)>.6,
                                     len(re.findall(r'[A-Za-z]',source_text))>=100))
    invisible_pages=[]
    with fitz.open(path) as doc:
        if len(doc)!=len(selected):issues.append(dict(code='page_count'))
        for i,page in enumerate(doc):
            # Match PyMuPDF's ordinary text extraction flags. Its bare
            # get_textpage() omits TEXT_USE_CID_FOR_UNKNOWN_UNICODE, turning
            # preserved font CIDs into U+FFFD despite a valid visible glyph.
            textpage=page.get_textpage(flags=fitz.TEXTFLAGS_TEXT);text=page.get_text(textpage=textpage)
            if extracted_pages is not None:extracted_pages.append(text)
            spans=[s for b in page.get_text('dict',textpage=textpage)['blocks'] if 'lines' in b for l in b['lines'] for s in l['spans']]
            if repeated_top_text(spans,page.cropbox.height):
                issues.append(dict(code='repeated_top_text',page=i+1))
            # Text extraction uses unrotated page coordinates; page.rect is in
            # display coordinates. Compare in one space, including rotated PDFs.
            display=[fitz.Rect(s['bbox'])*page.rotation_matrix for s in spans]
            overflow=[box for box in display if not (page.rect+(-.5,-.5,.5,.5)).contains(box)]
            if overflow:issues.append(dict(code='outside_page',page=i+1,count=len(overflow)))
            replacement_count=text.count('\ufffd')
            source_count=inherited[i] if i<len(inherited) else 0
            if replacement_count>source_count:
                issues.append(dict(code='new_replacement_glyph',page=i+1,count=replacement_count-source_count))
            korean_count=len(re.findall(r'[가-힣]',text))
            hidden_korean=sum(len(re.findall(r'[가-힣]',span['text'])) for span in spans if span.get('alpha',255)<=10)
            if i<len(scan_sources):
                is_scan,searchable=scan_sources[i]
                if is_scan and ((korean_count>=20 and hidden_korean>=korean_count*.8)
                                or (searchable and korean_count<20)):
                    invisible_pages.append(selected[i]+1)
            pages.append(dict(source_page=selected[i]+1 if i<len(selected) else None,korean_characters=korean_count,text_characters=len(text),outside_page=len(overflow),inherited_replacement_glyphs=min(replacement_count,source_count)))
    if invisible_pages:issues.append(dict(code='translated_text_invisible',count=len(invisible_pages),source_pages=invisible_pages))
    return dict(status='passed' if not issues else 'failed',scope='page count, glyph extraction, page bounds, repeated top text and hidden Korean on scan-backed pages; not semantic or full overlap certification',issues=issues,pages=pages)



def tracking_status(path):
    from .storage import read
    if not path.exists():return dict(status='failed',parsed_translation_units=0,units_with_no_output=0,reason='translation tracker missing')
    found=[]
    def visit(value):
        if isinstance(value,dict):
            if 'pdf_unicode' in value and value.get('input'):found.append(value)
            else:
                for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(read(path))
    missing=[v for v in found if not isinstance(v.get('output'),str) or not v['output'].strip()]
    return dict(status='passed' if found and not missing else 'failed',parsed_translation_units=len(found),units_with_no_output=len(missing),
        reason='no tracked translation inputs' if not found else None,
        scope='BabelDOC tracked translation inputs; not OCR recall or independent semantic coverage')


def quantity_relation_status(path):
    """Recheck tracked outputs, including translations restored from native cache."""
    from .storage import read
    from .quantity_relations import REVISION, errors
    if not path.exists():
        return dict(revision=REVISION,status='failed',checked_units=0,
                    issues=[dict(code='translation_tracker_missing')])
    found=[]
    def visit(value):
        if isinstance(value,dict):
            if 'pdf_unicode' in value and value.get('input'):
                found.append(value)
            else:
                for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(read(path))
    issues=[]
    for index,row in enumerate(found):
        target=row.get('output')
        if not isinstance(target,str) or not target.strip():
            continue  # tracking_status reports missing output separately.
        problems=errors(row['input'],target)
        if problems:issues.append(dict(tracked_unit=index,codes=problems))
    return dict(revision=REVISION,status='failed' if issues or not found else 'passed',
                checked_units=len(found),issues=issues,
                scope='Explicit number-unit/identifier/group and defined-acronym relations in tracked source and output; not semantic certification')
