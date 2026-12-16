import sys,logging,faulthandler,os
from datetime import datetime
from pathlib import Path
from .pipeline import run
if __name__=='__main__':
    folder=Path(sys.argv[1]);logging.basicConfig(filename=folder/'worker.log',level=logging.INFO,encoding='utf-8')
    with (folder/'crash-trace.log').open('a',encoding='utf-8') as crash_log:
        crash_log.write(f'Worker started {datetime.now().isoformat()} pid={os.getpid()}\n')
        crash_log.flush()
        faulthandler.enable(file=crash_log,all_threads=True)
        try:run(folder)
        except BaseException:logging.exception('Worker failed');raise
        finally:faulthandler.disable()
