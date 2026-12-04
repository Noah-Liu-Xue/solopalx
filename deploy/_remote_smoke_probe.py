# -*- coding: utf-8 -*-
import sys, inspect
sys.path.insert(0, "/opt/solopalx/backend")
from app.services import verify_code_service as _vc
_r = _vc.send_code('not-an-email', 'reset')
print('① sync send_code 返回:', type(_r).__name__, _r)
_c = _vc.send_code_async('not-an-email', 'reset')
print('② send_code_async 调用返回:', type(_c).__name__)
print('   hasattr(__await__):', hasattr(_c, '__await__'), '| inspect.iscoroutine:', inspect.iscoroutine(_c))
try:
    _c.close()
except Exception as e:
    print('   close:', type(e).__name__)
print('SMOKE_PROBE_DONE')
