from babelko.upstream import assets
from babelko.storage import root,digest
if __name__=='__main__':
    from babelko.ocr import OCR_SHA
    target=root()/'assets/ocr';target.mkdir(parents=True,exist_ok=True)
    if not (target/'eng.traineddata').exists():
        import httpx
        url='https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/e12c65a915945e4c28e237a9b52bc4a8f39a0cec/eng.traineddata'
        temporary=target/'eng.traineddata.downloading'
        try:
            with httpx.stream('GET',url,timeout=60,follow_redirects=False,trust_env=False) as response:
                response.raise_for_status();size=0
                with temporary.open('wb') as stream:
                    for chunk in response.iter_bytes():
                        size+=len(chunk)
                        if size>15400601:raise ValueError('Unexpected OCR model size')
                        stream.write(chunk)
            if temporary.stat().st_size!=15400601 or digest(temporary)!=OCR_SHA:raise ValueError('OCR checksum mismatch')
            temporary.replace(target/'eng.traineddata')
        finally:temporary.unlink(missing_ok=True)
    print(assets())
