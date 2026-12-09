import pathlib,plistlib,tempfile,unittest
import test_core
from diagnostics import version_info
class VersionTests(unittest.TestCase):
    def test_reads_installed_bundle_not_legacy_literal(self):
        with tempfile.TemporaryDirectory() as tmp:
            contents=pathlib.Path(tmp)/'Inij.app'/'Contents';backend=contents/'Resources'/'backend';backend.mkdir(parents=True)
            module=backend/'diagnostics.py';module.write_text('# fixture')
            with (contents/'Info.plist').open('wb') as f:plistlib.dump({'CFBundleShortVersionString':'9.8.7','CFBundleVersion':'123'},f)
            result=version_info(module)
            self.assertEqual(result['version'],'9.8.7');self.assertEqual(result['build'],'123')
            original=result['backendSHA256'];module.write_text('# changed')
            self.assertNotEqual(version_info(module)['backendSHA256'],original)
    def test_missing_version_is_unknown_not_invented(self):
        with tempfile.TemporaryDirectory() as tmp:
            module=pathlib.Path(tmp)/'backend'/'diagnostics.py';module.parent.mkdir()
            self.assertIsNone(version_info(module)['version'])
    def test_source_version_comes_from_plist(self):
        expected=plistlib.loads((pathlib.Path(__file__).resolve().parents[1]/'macos/Info.plist').read_bytes())
        result=version_info();self.assertEqual(result['version'],expected['CFBundleShortVersionString']);self.assertEqual(result['build'],expected['CFBundleVersion'])
