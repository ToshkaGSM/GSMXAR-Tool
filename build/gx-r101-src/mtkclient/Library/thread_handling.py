# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
from queue import Queue

def writedata(filename, rq: Queue):
    """
    Optimized writer: uses buffered I/O and larger writes
    """
    try:
        with open(filename, 'wb', buffering=8 * 1024 * 1024) as wf:
            while True:
                block = rq.get(timeout=300)
                if block is None:
                    break
                try:
                    wf.write(block)
                except Exception as e:
                    print(f'Write error: {e}')
                    break
    except Exception as e:
        print(f'Writer thread exception: {e}')
    finally:
        rq.task_done()
