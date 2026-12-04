from meshpay.analysis.radio.run_validation import assess_outcome


def timing():
    return dict(traffic_duration_s=540.,settle_time_s=60.,network_raw_covers_settle=True)


def test_late_confirmations_are_progress_and_deadline_failure_is_separate():
    metrics=dict(n_created=1080,n_to_deliveries=3802,n_confirmed=58,n_certified_60s=0,n_accepted=26,router_traces_complete=True)
    status=dict(status='PASS',exit_code=0,router_trace_status='PASS')
    report=assess_outcome(metrics,status,timing())
    assert all(report['checks'].values())
    assert report['confirmed_by_end']==58 and report['confirmed_within_60s']==0
    assert report['deadline_outcome']=='NO_CONFIRMATIONS_WITHIN_60S'


def test_partial_router_traces_cannot_be_promoted_by_a_process_pass():
    metrics=dict(n_created=1080,n_to_deliveries=3802,n_confirmed=58,n_certified_60s=0,router_traces_complete=False)
    report=assess_outcome(metrics,dict(status='PASS',exit_code=0,router_trace_status='PARTIAL'),timing())
    assert report['checks']['payment_progress']
    assert not report['checks']['router_traces_complete']


def test_no_run_end_confirmation_or_missing_timing_still_fails():
    metrics=dict(n_created=10,n_to_deliveries=10,n_confirmed=0,n_certified_60s=0)
    report=assess_outcome(metrics,dict(status='PASS',exit_code=0),{})
    assert not report['checks']['payment_progress'] and not report['checks']['timing_valid']

def test_failed_launch_with_missing_reports_gets_explicit_diagnostics(tmp_path):
    from meshpay.analysis.radio.run_validation import assess_run
    report,attribution=assess_run(tmp_path,include_radio=False)
    assert not report['run_valid'] and attribution is None
    assert not report['checks']['required_reports_complete']
    assert len(report['input_errors'])==4
