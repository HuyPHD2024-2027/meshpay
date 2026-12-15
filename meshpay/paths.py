"""Repository and configurable publication paths, independent of module depth."""
import os
from pathlib import Path
PACKAGE_ROOT = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('MESHPAY_ROOT', PACKAGE_ROOT.parent)).resolve()
CONFIGS_ROOT = ROOT / 'configs'
NATIVE_ROOT = PACKAGE_ROOT / 'network/wifi6/native'
ROUTING_ROOT = PACKAGE_ROOT / 'dtn/routing'
RESULTS_ROOT = ROOT / 'results'
FIGURES_ROOT = RESULTS_ROOT / 'figures'
LATEX_ROOT = Path(os.environ.get('MESHPAY_LATEX_ROOT',ROOT.parent/'Latex'))
SLIDES_ROOT = LATEX_ROOT/'Presentations/Second_Year_PHD_Report_Slides'
