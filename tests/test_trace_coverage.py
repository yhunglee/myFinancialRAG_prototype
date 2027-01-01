from RAGAS_folder.trace_report import decimal_coverage


def test_exact_equivalent_decimals_not_partial_digits():
    assert decimal_coverage(['Sales 1,200.00; margin 42.0%; yield 0.30%'], ['1200', '42', '0.3'])
    assert not decimal_coverage(['42.01% and 142%'], ['42'])
    assert not decimal_coverage(['1,200.00'], ['200'])
    assert not decimal_coverage(['-42.0%'], ['42'])
    assert not decimal_coverage([], [])

def test_wrong_operation_or_field_cannot_pass_on_same_value():
    import pytest
    from RAGAS_folder.trace_report import check_operation
    from finance_trace import FORMULAS
    expected = dict(operation='growth_pct', operands=[dict(metric='net'), dict(metric='net')])
    trace = dict(operation='growth', formula=FORMULAS['growth'], operands=[dict(metric='淨利'), dict(metric='淨利')])
    check_operation(expected, trace)
    for altered in (dict(trace, formula='a-b'), dict(trace, operation='ratio'),
                    dict(trace, operands=[dict(metric='營收'), dict(metric='淨利')])):
        with pytest.raises(ValueError):
            check_operation(expected, altered)

def test_paired_report_selects_used_only_on_new_side(tmp_path, monkeypatch):
    from RAGAS_folder import paired_report
    before, after = tmp_path / 'before', tmp_path / 'after'
    before.mkdir()
    after.mkdir()
    def read(folder, row, *, used=False):
        assert used == (folder == after)
        return {'scores': {'faithfulness': float(used)}}
    monkeypatch.setattr(paired_report, 'read', read)
    rows = [dict(id='one', category='lookup')]
    output = list(paired_report.compare(before, after, rows, used=True))
    assert ['all', 'faithfulness', 1, 0, 1, 1] in output
