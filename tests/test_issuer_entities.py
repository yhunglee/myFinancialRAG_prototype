from entity_normalizer import StockEntityNormalizer


def test_new_issuers():
    normalizer = StockEntityNormalizer()
    for name, code in zip('聯電 日月光投控 瑞昱 聯詠 世芯-KY 創意 力成 矽力*-KY'.split(),
                          '2303 3711 2379 3034 3661 3443 6239 6415'.split(), strict=True):
        assert normalizer.normalize(name)['canonical_ticker'] == code + '.TW'
        assert normalizer.normalize(code)['canonical_ticker'] == code + '.TW'
    assert not normalizer.extract_entities_from_text('創意寫作，努力成長，123030')
    assert normalizer.extract_entities_from_text('比較聯電與創意的營收')[1]['canonical_ticker'] == '3443.TW'
