import unittest
from decimal import Decimal as D

from RAGAS_folder.holdout_audit import classify, calculate, probe, source_number, coverage


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.line = '[1101 2026-12-29 本益比 觀測日2026-12-30](https://example.org)：2 倍'
        self.text = '本益比：2 倍。\n' + self.line

    def check(self, text, supported=True):
        return classify(text, '本益比', D(2), '倍', [self.line], supported)

    def test_exact(self):
        self.assertEqual(self.check(self.text), 'supported')

    def test_wrong_result_even_if_operand_matches(self):
        self.assertEqual(self.check(self.text.replace('2 倍', '-2 倍', 1)), 'contradicted')

    def test_bad_unit(self):
        self.assertEqual(self.check(self.text.replace('倍', '%')), 'contradicted')

    def test_bad_operand(self):
        self.assertEqual(self.check(self.text[:-3]+'3 倍'), 'contradicted')

    def test_unsupported(self):
        for text in [self.text.splitlines()[0], self.text+'\n其他事實', self.text.replace('org','com')]:
            self.assertEqual(self.check(text), 'unsupported')
        self.assertEqual(self.check(self.text, False), 'unsupported')

    def test_wrong_winner(self):
        self.assertEqual(classify('甲較高：2 倍。', '乙較高', D(2), '倍', [], True), 'contradicted')

    def test_math(self):
        self.assertEqual(calculate('growth_pct', [D(1), D(32)]), D('-96.88'))
        self.assertEqual(calculate('inverse_pct', [D(32)]), D('3.13'))
        self.assertEqual(calculate('difference', [D(1), D(2)]), -1)

    def test_label(self):
        self.assertEqual(source_number('net', 'Net sales 42 Net income 1,234 999', '2330'), 1234)

    def test_no_router_not_refusal(self):
        self.assertEqual(probe('請評估未來', '2026-01-01')[0], 'unrouted')

    def test_overlap_requires_same_revision_and_adjacency(self):
        overlap = '0123456789' * 5
        chunks = [dict(metadata=dict(chunk_index=1, revision='A'), text='head'+overlap),
                  dict(metadata=dict(chunk_index=2, revision='A'), text=overlap+'tail')]
        quote = 'head'+overlap+'tail'
        self.assertEqual(coverage(quote, chunks), 'overlap')
        chunks[1]['metadata']['revision'] = 'B'
        self.assertIsNone(coverage(quote, chunks))
        chunks[1]['metadata'].update(revision='A', chunk_index=3)
        self.assertIsNone(coverage(quote, chunks))

    def test_wrong_source_label(self):
        with self.assertRaises(ValueError):
            source_number('net', 'consolidated revenue of NT$100 million', '2454')
