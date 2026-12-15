"""The Insights tests swap module globals by plain assignment (``D.er = ...``, ``I.dr = ...``),
written when each file ran in its own process. In the one pytest run (3.0.0) a swap would
leak into every later test, Load Juggler's included, so each test gets the Insights
modules' globals back as they were."""
import sys

import pytest

_PKG = "custom_components.dynamic_ocpp_evse.insights"


@pytest.fixture(autouse=True)
def _restore_insights_globals():
    mods = [m for n, m in list(sys.modules.items()) if m is not None and (n == _PKG or n.startswith(_PKG + "."))]
    saved = [(m, dict(vars(m))) for m in mods]
    yield
    for m, before in saved:
        now = vars(m)
        for k in [k for k in now if k not in before]:
            del now[k]
        now.update(before)
