from types import SimpleNamespace
from unittest.mock import Mock
from RAGAS_folder.score_graph import score_one


class IncompleteOutputException(Exception):
    pass


def test_only_truncation_retries():
    for failure in [None,IncompleteOutputException('limit'),ConnectionError('offline')]:
        normal=Mock()
        normal.score.side_effect=failure
        normal.score.return_value=SimpleNamespace(value=0)
        extended=Mock()
        extended.score.return_value=SimpleNamespace(value=.2)
        judges={'x':normal,'extended':{'x':extended}}
        record={'scores':{},'errors':{}}
        score_one(record,'x',judges,{'response':'unchanged'})
        normal.score.assert_called_once_with(response='unchanged')
        if isinstance(failure,IncompleteOutputException):
            extended.score.assert_called_once_with(response='unchanged')
            assert record['scores']['x']==.2 and record['history']['x'] and not record['errors']
        else:
            extended.score.assert_not_called()
            assert record['errors'] if failure else record['scores']['x']==0
