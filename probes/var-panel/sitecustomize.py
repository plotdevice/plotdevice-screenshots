# loaded by the app's (or the command line tool's) embedded python via PYTHONPATH; only probes when asked to
import os
if os.environ.get('PD_VARPANEL_DIR'):
    import varpanel
    varpanel.start()
