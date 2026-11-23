"""Local searchable input for scans; original PDF remains separate."""
import math,shutil,re,hashlib,json,uuid,statistics
from pathlib import Path
import pymupdf as fitz
from .storage import digest,save,read
OCR_SHA='8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba'


def image_coverage(page):
    """Fraction of the page covered by raster images, without double counting."""
    # Union, rather than sum: repeated/overlapping images must not make a
    # small illustration look like a full-page scan.
    boxes=[fitz.Rect(x['bbox']) & page.rect for x in page.get_image_info()]
    xs=sorted({x for b in boxes if not b.is_empty for x in (b.x0,b.x1)})
    area=0
    for left,right in zip(xs,xs[1:]):
        intervals=sorted((b.y0,b.y1) for b in boxes if b.x0<right and b.x1>left)
        height=0;end=-math.inf
        for lo,hi in intervals:
            height+=max(0,hi-max(lo,end));end=max(end,hi)
        area+=(right-left)*height
    return area/page.rect.get_area() if page.rect.get_area() else 0


def invisible_ocr(page):
    """Recognize a searchable scan whose text layer cannot actually be seen."""
    spans=[span for block in page.get_text('dict')['blocks']
           for line in block.get('lines',[]) for span in line['spans']]
    hidden=sum(len(re.findall(r'[A-Za-z]',span['text']))
               for span in spans if span.get('alpha',255)<=10)
    visible=sum(len(re.findall(r'[A-Za-z]',span['text']))
                for span in spans if span.get('alpha',255)>10)
    return hidden>=100 and hidden>=visible*3


def needs_ocr(page,mode):
    if mode=='off':return False
    if mode=='force':return True
    if image_coverage(page)<=.6:return False
    if invisible_ocr(page):return True
    text=page.get_text()
    compact=re.sub(r'\s','',text)
    fragmented=sum(len(re.sub(r'\s','',m[0])) for m in re.finditer(r'(?:\b[A-Za-z]\s+){4,}[A-Za-z]\b',text))
    return len(text.strip())<100 or (len(compact)>80 and fragmented/len(compact)>.12) or compact.count('\ufffd')>max(3,len(compact)*.02)


def data_path():
    from .storage import root
    path=root()/'assets/ocr'
    return path if (path/'eng.traineddata').is_file() else None


def prepare(source,destination,mode='auto',progress=print,cancel=lambda:False,selected=None,report_path=None):
    if mode not in {'auto','off','force'}:raise ValueError('OCR 설정 오류')
    # Leave native PDFs byte-for-byte intact: page-by-page grafting discards
    # outlines and transparency groups and repeats shared font resources.
    with fitz.open(source) as doc:
        needed=[];rotated=[]
        for i,page in enumerate(doc):
            if cancel():raise InterruptedError('취소됨')
            if selected is not None and i not in selected:continue
            if page.rotation:rotated.append(i)
            if needs_ocr(page,mode):needed.append(i)
    report_path=Path(report_path) if report_path else Path(destination).with_suffix('.transformations.json')
    if not needed and not rotated:
        shutil.copyfile(source,destination);save(report_path,dict(pages=[]));return []
    done=[];transforms=[];result=fitz.open();validated_data=None
    cache=Path(destination).parent/'primary-ocr-pages';cache.mkdir(exist_ok=True)
    source_sha=digest(source) if needed else None;implementation=digest(Path(__file__))
    cache_hits=0
    with fitz.open(source) as doc:
        for i,page in enumerate(doc):
            if cancel():raise InterruptedError('취소됨')
            if i in needed:
                signature=hashlib.sha256(json.dumps([source_sha,implementation,OCR_SHA,i,list(page.rect),page.rotation]).encode()).hexdigest()
                cached=cache/f'page-{i+1}.pdf';manifest=cached.with_suffix('.json')
                row=read(manifest) if manifest.is_file() else {}
                if row.get('signature')==signature and cached.is_file() and digest(cached)==row.get('sha256'):
                    with fitz.open(cached) as recognized:result.insert_pdf(recognized)
                    cache_hits+=1;done.append(i);progress(f'저장된 로컬 OCR 재사용 {i+1}/{len(doc)}');continue
                if validated_data is None:
                    validated_data=data_path()
                    if not validated_data or digest(validated_data/'eng.traineddata')!=OCR_SHA:raise RuntimeError('검증된 영어 OCR 데이터가 필요합니다. 설정 준비를 다시 실행하세요.')
                data=validated_data
                progress(f'로컬 OCR {i+1}/{len(doc)}')
                scale=min(220/72,3500/max(page.rect.width,page.rect.height),math.sqrt(12000000/page.rect.get_area()))
                pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,alpha=False)
                pix.set_dpi(round(72*scale),round(72*scale))
                raw=pix.pdfocr_tobytes(language='eng',tessdata=str(data))
                with fitz.open('pdf',raw) as recognized:
                    # pdfocr uses rounded DPI; normalize physical geometry.
                    normalized=result.new_page(width=page.rect.width,height=page.rect.height)
                    import numpy as np
                    pixels=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width,3).copy()
                    rx=pix.width/recognized[0].rect.width;ry=pix.height/recognized[0].rect.height
                    raw_lines=[line for block in recognized[0].get_text('dict')['blocks'] for line in block.get('lines',[])]
                    lines=[]
                    for line in raw_lines:
                        # The outermost strip of a scan often contains a black
                        # border that Tesseract calls letters with huge fonts.
                        if line['bbox'][3]<max(10,recognized[0].rect.height*.015):continue
                        if unsupported_margin_artifact(line,pixels,rx,ry,recognized[0].rect.width):continue
                        kept=[s for s in line['spans'] if s['text'].strip() and
                              not unsupported_punctuation(s,pixels,rx,ry)]
                        if kept:lines.append({**line,'spans':kept})
                    spans=[s for line in lines for s in line['spans']]
                    for span in spans:
                        x0,y0,x1,y1=span['bbox']
                        pixels[max(0,int(y0*ry)-2):min(pix.height,math.ceil(y1*ry)+2),max(0,int(x0*rx)-2):min(pix.width,math.ceil(x1*rx)+2)]=255
                    clean=fitz.Pixmap(fitz.csRGB,pix.width,pix.height,pixels.tobytes(),False)
                    normalized.insert_image(normalized.rect,pixmap=clean)
                    # Reconstruct actual glyphs at OCR positions. The original ink
                    # was removed from this input copy, so normal PDF typesetting
                    # removes English without scan-mask ghosts or glyphless numbers.
                    font=fitz.Font('helv');sx=page.rect.width/recognized[0].rect.width;sy=page.rect.height/recognized[0].rect.height
                    lines=split_merged_column_lines(lines,recognized[0].rect.width)
                    prose_sizes=[statistics.median(s['size'] for s in line['spans'] if s['text'].strip())
                                 for line in lines if len(''.join(s['text'] for s in line['spans']).strip())>25]
                    body_size=(statistics.median(prose_sizes) if prose_sizes else 12)*sy
                    line_tops=sorted(line['bbox'][1]*sy for line in lines)
                    runs=[]
                    for line in lines:
                        items=sorted([s for s in line['spans'] if s['text'].strip()],key=lambda s:s['bbox'][0])
                        if not items:continue
                        line_size=statistics.median(s['size'] for s in items)*sy
                        groups=[]
                        for span in items:
                            if not groups or (span['bbox'][0]-groups[-1][-1]['bbox'][2])*sx>line_size*2.5:groups.append([])
                            groups[-1].append(span)
                        for group in groups:
                            text=' '.join(s['text'].strip() for s in group)
                            x0=min(s['bbox'][0] for s in group)*sx;x1=max(s['bbox'][2] for s in group)*sx
                            top=min(s['bbox'][1] for s in group)*sy
                            gap=min((abs(top-y) for y in line_tops if abs(top-y)>body_size*.5),default=math.inf)
                            limit=max(body_size*.65,gap*.7) if gap<body_size*1.8 else body_size*1.35
                            size=min(line_size,limit)
                            baseline=min(s['bbox'][1] for s in group)*sy+size*.9
                            origin=fitz.Point(x0,baseline);width=font.text_length(text,fontsize=size)
                            if width<=0:continue
                            runs.append(dict(text=text,origin=origin,size=size,width=width,bbox=(x0,min(s['bbox'][1] for s in group)*sy,x1,max(s['bbox'][3] for s in group)*sy)))
                    for run in reading_order(runs,page.rect.width):
                        origin=run['origin'];x0,y0,x1,y1=run['bbox']
                        normalized.insert_text(origin,run['text'],fontsize=run['size'],fontname='helv',
                            morph=(origin,fitz.Matrix((x1-x0)/run['width'],1)))
                pending=cache/('page-'+str(i+1)+'-'+uuid.uuid4().hex+'.pdf')
                with fitz.open() as one:
                    one.insert_pdf(result,from_page=len(result)-1,to_page=len(result)-1)
                    one.save(pending,garbage=4,deflate=True,clean=False)
                sha=digest(pending);pending.replace(cached)
                save(manifest,dict(signature=signature,sha256=sha))
                done.append(i)
            else:
                result.insert_pdf(doc,from_page=i,to_page=i)
                from .pdf_preservation import copy_group
                copy_group(doc,page,result,result[-1])
                if i in rotated:
                    # Translate horizontal native text in its canonical page
                    # coordinates, then restore metadata rotation on export.
                    directions=[(line.get('dir',(1,0)),sum(len(s['text']) for s in line['spans'])) for block in page.get_text('dict')['blocks'] for line in block.get('lines',[])]
                    horizontal=sum(n for (x,y),n in directions if abs(x)>.8)
                    vertical=sum(n for (x,y),n in directions if abs(y)>.8)
                    if horizontal>max(10,vertical*2):
                        result[-1].set_rotation(0);restore=page.rotation
                    else:
                        result[-1].remove_rotation();restore=0
                    transforms.append(dict(source_page=i+1,original_rotation=page.rotation,restore_rotation=restore))
        result.set_metadata(doc.metadata)
        result.set_toc(doc.get_toc())
    result.save(destination,garbage=4,deflate=True,clean=False);result.close()
    save(report_path,dict(pages=transforms,ocr_cache=dict(hits=cache_hits,created=len(done)-cache_hits)));return done


def reading_order(runs,width):
    # OCR stream order can alternate left/right on every physical line. Require
    # repeated substantial lines in both columns before serializing by column.
    candidates=[r for r in runs if width*.25<r['bbox'][2]-r['bbox'][0]<width*.55]
    anchors=[]
    for item in sorted(candidates,key=lambda r:r['bbox'][0]):
        if not anchors or item['bbox'][0]-anchors[-1][0]['bbox'][0]>width*.12:anchors.append([])
        anchors[-1].append(item)
    anchors=[g for g in anchors if len(g)>=3]
    if len(anchors)!=2 or anchors[1][0]['bbox'][0]-anchors[0][0]['bbox'][0]<width*.25:
        return physical_line_order(runs)
    left_end=statistics.median(r['bbox'][2] for r in anchors[0])
    right_start=statistics.median(r['bbox'][0] for r in anchors[1])
    if left_end>=right_start-3:return physical_line_order(runs)
    gap=(left_end+right_start)/2
    wide=[r for r in runs if r['bbox'][0]<gap<r['bbox'][2]]
    boundaries=sorted(r['bbox'][1] for r in wide)
    paired=[r for group,other in ((anchors[0],anchors[1]),(anchors[1],anchors[0]))
            for r in group if any(abs(r['bbox'][1]-s['bbox'][1])<=max(12,r['bbox'][3]-r['bbox'][1]) for s in other)]
    body_bottom=max(r['bbox'][3] for r in paired) if paired else max(r['bbox'][3] for group in anchors for r in group)
    tail=[r for r in runs if r not in wide and r['bbox'][1]>body_bottom+12]
    def key(run):
        x0,y0,x1,y1=run['bbox']
        if run in tail:return len(boundaries)*2+2,0,y0,x0
        if run in wide:band=2*sum(y0>y for y in boundaries)+1
        else:band=2*sum(y0>y for y in boundaries)
        return band,0 if run in wide else (1 if (x0+x1)/2<gap else 2),y0,x0
    buckets={}
    for run in runs:
        group=key(run)[:2]
        buckets.setdefault(group,[]).append(run)
    return [run for group in sorted(buckets) for run in physical_line_order(buckets[group])]


def physical_line_order(runs):
    """Sort fragments on the same printed baseline left-to-right."""
    lines=[]
    for run in sorted(runs,key=lambda r:((r['bbox'][1]+r['bbox'][3])/2,r['bbox'][0])):
        x0,y0,x1,y1=run['bbox'];center=(y0+y1)/2;height=y1-y0
        candidates=[line for line in lines
                    if abs(center-line[0])<=max(2,min(height,line[1])*.55) and
                    abs(y0-statistics.median(r['bbox'][1] for r in line[2]))<=max(3,min(height,line[1])*.5)]
        if candidates:
            line=min(candidates,key=lambda line:abs(center-line[0]))
            line[2].append(run)
            line[0]=sum((r['bbox'][1]+r['bbox'][3])/2 for r in line[2])/len(line[2])
        else:lines.append([center,height,[run]])
    return [run for line in sorted(lines,key=lambda line:line[0])
            for run in sorted(line[2],key=lambda r:r['bbox'][0])]


def split_merged_column_lines(lines,width):
    """Separate OCR lines that accidentally join the two prose columns.

    Require several independently detected lines in *both* columns first.
    A full-width heading on a single-column page is left untouched.
    """
    left=[];right=[]
    for line in lines:
        x0,_,x1,_=line['bbox'];span=x1-x0
        if not width*.25<span<width*.55:continue
        if x0<width*.25:left.append(line)
        elif x0>width*.42:right.append(line)
    if len(left)<3 or len(right)<3:return lines
    left_end=statistics.median(line['bbox'][2] for line in left)
    right_start=statistics.median(line['bbox'][0] for line in right)
    if left_end>=right_start-3:return lines
    gap=(left_end+right_start)/2
    if not width*.32<gap<width*.68:return lines
    top=max(min(line['bbox'][1] for line in left),min(line['bbox'][1] for line in right))
    bottom=min(max(line['bbox'][3] for line in left),max(line['bbox'][3] for line in right))
    result=[]
    for line in lines:
        if not top<=line['bbox'][1]<=bottom or not line['bbox'][0]<gap<line['bbox'][2]:
            result.append(line);continue
        sides=[[],[]]
        for span in line['spans']:
            x0,_,x1,_=span['bbox']
            sides[int((x0+x1)/2>=gap)].append(span)
        if min(sum(bool(re.search(r'[A-Za-z0-9]',s['text'])) for s in side) for side in sides)<3:
            result.append(line);continue
        for side in sides:
            result.append({**line,'spans':side,
                           'bbox':(min(s['bbox'][0] for s in side),min(s['bbox'][1] for s in side),
                                   max(s['bbox'][2] for s in side),max(s['bbox'][3] for s in side))})
    return result


def unsupported_punctuation(span,pixels,rx,ry):
    """Drop isolated punctuation OCR only when its source pixels are blank."""
    value=span['text'].strip()
    if any(ch.isalnum() for ch in value):return False
    x0,y0,x1,y1=span['bbox'];height,width=pixels.shape[:2]
    if value in '{}[]|_~' and (x1-x0)*(y1-y0)<2:return True
    if len(value)<2 and (x1-x0)*(y1-y0)>=4:return False
    a=max(0,int(x0*rx)-2);b=min(width,math.ceil(x1*rx)+2)
    c=max(0,int(y0*ry)-2);d=min(height,math.ceil(y1*ry)+2)
    if a>=b or c>=d:return False
    ink=(pixels[c:d,a:b].min(axis=2)<180).mean()
    return ink==0 or ((x1-x0)*(y1-y0)<4 and ink<.05)


def unsupported_margin_artifact(line,pixels,rx,ry,width):
    """Do not turn a solid scan-hole at the page edge into a word."""
    x0,y0,x1,y1=line['bbox']
    if not (x1<width*.09 or x0>width*.91):return False
    value=''.join(s['text'] for s in line['spans']).strip()
    letters=len(re.findall(r'[A-Za-z0-9]',value))
    if letters>3:return False
    if letters<=1 and (x1<width*.05 or x0>width*.95):return True
    height,pixel_width=pixels.shape[:2]
    a=max(0,int(x0*rx)-2);b=min(pixel_width,math.ceil(x1*rx)+2)
    c=max(0,int(y0*ry)-2);d=min(height,math.ceil(y1*ry)+2)
    if a>=b or c>=d:return False
    ink=(pixels[c:d,a:b].min(axis=2)<150).mean()
    return ink>.35 or '\ufffd' in value
