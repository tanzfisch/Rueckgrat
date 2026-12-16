"""#286 chat's RowSelector is the shared one of rueckgrat_client (rueckgrat_client.ui.row_selector), so the surveillance app uses the same"""
import sys

import rueckgrat_client.ui.row_selector as _shared

sys.modules[__name__] = _shared
