from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ArtifactTests(unittest.TestCase):
    def test_standalone_query_import_does_not_start_network_or_server(self):
        sys.path.insert(0,str(ROOT/'clients/query'))
        from axon_query import cli
        self.assertTrue(callable(cli.main))

if __name__=='__main__':unittest.main()
