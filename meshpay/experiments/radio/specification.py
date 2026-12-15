"""Approved 20-client radio base case; independent of historical T+."""
from meshpay.experiments.liveness.specs import BtvnCaseSpec
SPEC = BtvnCaseSpec(case_id='base_ax5_audit_r3_20c_8a_2tps_540s_60s',campaign='radio-v2',
    description='20 clients, 8 authorities, audit-r3, no attacks',clients=20,authorities=8,
    routing='epidemic',area_width=200.,area_height=160.,node_range=30.,payment_rate=2.,
    warmup=0.,duration=540.,settle_time=60.,max_store_bundles=1024,max_store_bytes=0,
    max_bundles_per_exchange=128,max_bytes_per_exchange=1048576)
