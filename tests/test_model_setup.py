import hashlib
import zipfile

import httpx
import pytest

from babelko import model_setup
from babelko.engine import resolve_snapshot_assets


def asset(name,data):
    return dict(name=name,size=len(data),sha256=hashlib.sha256(data).hexdigest(),url='https://example.test/'+name)


def test_interrupted_model_download_resumes_at_verified_byte(tmp_path):
    data=b'abcdef';spec=asset('model.gguf',data)
    (tmp_path/'model.gguf.part').write_bytes(data[:3])
    def handler(request):
        assert request.headers['Range']=='bytes=3-'
        return httpx.Response(206,headers={'Content-Range':'bytes 3-5/6'},content=data[3:])
    path=model_setup.download(spec,tmp_path,httpx.MockTransport(handler))
    assert path.read_bytes()==data
    assert not (tmp_path/'model.gguf.part').exists()


def test_model_download_rejects_wrong_resume_range(tmp_path,monkeypatch):
    data=b'abcdef';spec=asset('model.gguf',data)
    (tmp_path/'model.gguf.part').write_bytes(data[:3])
    monkeypatch.setattr(model_setup.time,'sleep',lambda _:None)
    def handler(request):
        return httpx.Response(206,headers={'Content-Range':'bytes 2-5/6'},content=data[3:])
    with pytest.raises(RuntimeError,match='범위'):
        model_setup.download(spec,tmp_path,httpx.MockTransport(handler))
    assert not (tmp_path/'model.gguf').exists()


def test_runtime_zip_cannot_escape_install_directory(tmp_path):
    archive=tmp_path/'runtime.zip'
    with zipfile.ZipFile(archive,'w') as writer:writer.writestr('../outside.exe',b'bad')
    with pytest.raises(ValueError,match='안전하지 않은'):
        model_setup.unpack_runtime([archive],tmp_path/'runtime')
    assert not (tmp_path/'outside.exe').exists()


def test_qwen_only_installer_registers_verified_local_files(tmp_path,monkeypatch):
    runtime_zip=tmp_path/'runtime.zip'
    with zipfile.ZipFile(runtime_zip,'w') as writer:writer.writestr('llama-server.exe',b'fake')
    runtime_bytes=runtime_zip.read_bytes();runtime_spec=asset('runtime.zip',runtime_bytes)
    model_bytes=b'fake-gguf';model_spec={**model_setup.MODEL_ASSETS['qwen38'],**asset('qwen.gguf',model_bytes)}
    monkeypatch.setattr(model_setup,'RUNTIME_ASSETS',(runtime_spec,))
    monkeypatch.setitem(model_setup.MODEL_ASSETS,'qwen38',model_spec)
    def handler(request):
        return httpx.Response(200,content=runtime_bytes if request.url.path.endswith('runtime.zip') else model_bytes)
    original=model_setup.download
    monkeypatch.setattr(model_setup,'download',lambda spec,directory:original(spec,directory,httpx.MockTransport(handler)))
    result=model_setup.install('qwen',home=tmp_path/'home')
    assert result['runtime_release']=='b11718'
    assert set(result['models'])=={'qwen38'}
    assert result['models']['qwen38']['options']['enable_thinking'] is False
    assert (tmp_path/'home/local_models.json').is_file()
    assert model_setup.install('qwen',verify_only=True,home=tmp_path/'home')['models']==result['models']


def test_saved_job_rebinds_deleted_legacy_assets_by_pinned_hash(tmp_path):
    current_model = tmp_path/'new'/'model.gguf'
    current_model.parent.mkdir()
    current_model.write_bytes(b'model')
    runtime = tmp_path/'new'/'runtime'
    runtime.mkdir()
    (runtime/'llama-server.exe').write_bytes(b'runtime')
    old = tmp_path/'deleted'
    snapshot = dict(model=dict(key='qwen38',path=str(old/'model.gguf'),sha256='pinned',
                               asset=dict(size=5)),runtime_dir=str(old/'runtime'))
    installed = dict(models=dict(qwen38=dict(path=str(current_model),sha256='pinned')),
                     runtime_dir=str(runtime))
    assert resolve_snapshot_assets(snapshot, installed)['model']['path'] == str(current_model)
    assert snapshot['runtime_dir'] == str(runtime)


def test_saved_job_rejects_model_with_different_hash(tmp_path):
    current_model = tmp_path/'model.gguf'
    current_model.write_bytes(b'model')
    snapshot = dict(model=dict(key='qwen38',path=str(tmp_path/'missing.gguf'),
                               sha256='original',asset=dict(size=5)),
                    runtime_dir=str(tmp_path/'missing-runtime'))
    installed = dict(models=dict(qwen38=dict(path=str(current_model),sha256='different')),
                     runtime_dir=str(tmp_path/'missing-runtime'))
    with pytest.raises(RuntimeError,match='로컬 모델'):
        resolve_snapshot_assets(snapshot,installed)


def test_new_job_reports_missing_model_before_creating_checkpoint(tmp_path,monkeypatch):
    import pymupdf
    from babelko import pipeline
    source = tmp_path/'source.pdf'
    with pymupdf.open() as document:
        document.new_page()
        document.save(source)
    missing = tmp_path/'deleted'/'model.gguf'
    runtime = tmp_path/'runtime'
    runtime.mkdir()
    (runtime/'llama-server.exe').write_bytes(b'runtime')
    registry = dict(models=dict(qwen38=dict(key='qwen38',path=str(missing),sha256='pinned',
                                          asset=dict(name='model.gguf',size=5))),
                    runtime_dir=str(runtime),runtime_release='b11718')
    monkeypatch.setattr('babelko.engine.registry',lambda:registry)
    monkeypatch.setattr(pipeline,'root',lambda:tmp_path)
    with pytest.raises(RuntimeError,match='로컬 모델'):
        pipeline.create(source,tmp_path,mode='qwen')
    assert not (tmp_path/'jobs').exists()


def test_installer_copies_verified_legacy_model_into_own_home(tmp_path,monkeypatch):
    from babelko.storage import save
    home = tmp_path/'new'
    home.mkdir()
    prior = tmp_path/'old'/'model.gguf'
    prior.parent.mkdir()
    prior.write_bytes(b'model')
    spec = {**model_setup.MODEL_ASSETS['qwen38'], **asset('model.gguf',b'model')}
    monkeypatch.setitem(model_setup.MODEL_ASSETS,'qwen38',spec)
    monkeypatch.setattr(model_setup,'runtime_valid',lambda *_:True)
    monkeypatch.setattr(model_setup,'download',lambda *_:pytest.fail('unexpected download'))
    save(home/'local_models.json',dict(model=dict(path=str(prior)),
                                       models=dict(qwen38=dict(path=str(prior)),unused=dict(path=str(prior)))))
    result = model_setup.install('qwen',home=home)
    assert result['models']['qwen38']['path'] == str(home/'models'/'model.gguf')
    assert set(result['models']) == {'qwen38'}
    assert 'model' not in result
    assert (home/'models'/'model.gguf').read_bytes() == b'model'
