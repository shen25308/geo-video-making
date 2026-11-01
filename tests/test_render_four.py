"""Behavior checks for captioned first video, verified reuse and video-only delivery."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

MODULE = Path(__file__).parents[1] / 'scripts/render_four.py'
spec = importlib.util.spec_from_file_location('render_four', MODULE)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
from captions import write_srt


class FourVideoProduction(unittest.TestCase):
    def fixture(self, root):
        source = root / 'input'
        (source / 'styles').mkdir(parents=True)
        (source / 'source.mp4').write_bytes(b'untouched source video bytes')
        write_srt([dict(start=.1, end=1., text='示例字幕'),
                   dict(start=27.193, end=28.093, text='第二句字幕')], source / 'source.srt')
        for variant in runner.VARIANTS:
            (source / 'styles' / f'{variant[0]}.json').write_text('{}')
        backgrounds = {name: root / f'{name}.png' for name in ('office', 'study', 'plants')}
        for name, path in backgrounds.items():
            path.write_bytes(name.encode())
        config = {'schema': 1, 'mode': 'full', 'preview_approved': True,
                  'preview_review': {'note': 'User confirmed all three previews',
                   'source_sha256': runner.digest(source / 'source.mp4'),
                   'background_sha256': {n: runner.digest(p) for n, p in backgrounds.items()}}}
        return source, backgrounds, config

    def media(self, duration):
        return dict(width=544, height=960, duration=duration, video_codec='h264',
                    audio_codec='aac', audio_duration=duration)

    def previous_delivery(self, root, source, backgrounds):
        reuse = root / 'reuse'
        reuse.mkdir()
        runner.save(reuse / 'report.json', dict(status='completed', mode='full', preview=False, video_count=4))
        (reuse / '01-original.mp4').write_bytes((source / 'source.mp4').read_bytes())
        runner.save(reuse / '01-original.report.json', dict(status='completed', source_sha256=runner.digest(source / 'source.mp4')))
        (reuse / 'source.srt').write_bytes((source / 'source.srt').read_bytes())
        for number, variant in enumerate(runner.VARIANTS, 2):
            name, _, background, style, speed = variant
            stem = f'{number:02d}-{name}'
            (reuse / f'{stem}.mp4').write_bytes(b'previous render ' + name.encode())
            write_srt([dict(c, start=c['start']/speed, end=c['end']/speed)
                       for c in runner.read_srt(source / 'source.srt')], reuse / f'{stem}.srt')
            runner.save(reuse / f'{stem}.report.json', {
                'status': 'completed', 'mode': 'full', 'preview': False, 'decode_passed': True,
                'speed': speed, 'mirror': True, 'style': runner.expected_style(source, variant),
                'background_preset': background, 'subtitle_style': style,
                'output': f'{stem}.mp4', 'rendered_subtitles': f'{stem}.srt',
                'background': {'config': {'source_sha256': runner.digest(source / 'source.mp4')},
                               'background_sha256': runner.digest(backgrounds[background])}})
        return reuse

    def fake_probe(self, path):
        variant = next((v for v in runner.VARIANTS if v[0] in path.name or v[0] == path.parent.name), None)
        return self.media(53.9 / variant[4] if variant else 53.9)

    def test_full_requires_both_recorded_and_explicit_approval(self):
        for approval in (False, 'true', 1, None):
            with self.subTest(approval=approval), self.assertRaises(ValueError):
                runner.resolve_mode('full', {'schema': 1, 'preview_approved': approval}, True)
        with self.assertRaises(ValueError):
            runner.resolve_mode('full', {'schema': 1, 'preview_approved': True}, False)
        self.assertEqual(runner.resolve_mode(None, {'schema': 1, 'mode': 'preview'}, False), 'preview')

    def test_approval_is_bound_to_current_source_and_backgrounds(self):
        with tempfile.TemporaryDirectory() as folder:
            source, backgrounds, config = self.fixture(Path(folder))
            with patch.object(runner, 'BACKGROUNDS', backgrounds):
                runner.validate_review(config, source / 'source.mp4')
                backgrounds['study'].write_bytes(b'changed background')
                with self.assertRaises(ValueError):
                    runner.validate_review(config, source / 'source.mp4')

    def test_first_command_burns_captions_at_original_speed_and_orientation(self):
        args = runner.original_command(Path('input'), Path('output'))
        for flag, value in [('--background', 'none'), ('--style', 'comic'), ('--speed', '1.0'), ('--mode', 'full')]:
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertIn('--srt', args)
        self.assertIn('--no-mirror', args)
        self.assertNotIn('--mirror', args)
        self.assertNotIn('--approve-preview', args)

    def test_verified_reuse_renders_only_first_and_delivers_only_four_mp4s(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, backgrounds, config = self.fixture(root)
            reuse = self.previous_delivery(root, source, backgrounds)
            output, calls = root / 'output', []
            source_bytes = (source / 'source.mp4').read_bytes()
            real_run = subprocess.run
            def fake_render(args, **kwargs):
                if Path(args[1]).name != 'make_video.py':
                    return real_run(args, **kwargs, capture_output=True, text=True)
                calls.append(args)
                job = Path(args[args.index('--output-dir') + 1])
                job.mkdir()
                (job / 'video.mp4').write_bytes(b'new captioned first video')
                (job / 'video.srt').write_bytes((source / 'source.srt').read_bytes())
                runner.save(job / 'report.json', dict(status='completed', mode='full', preview=False,
                            decode_passed=True, speed=1., mirror=False))
                return subprocess.CompletedProcess(args, 0)
            with patch.object(runner, 'BACKGROUNDS', backgrounds), patch.object(runner, 'probe', side_effect=self.fake_probe), patch.object(runner.subprocess, 'run', side_effect=fake_render):
                archive = runner.render(source, output, 'full', config, reuse)
                with self.assertRaises(FileExistsError):
                    runner.render(source, output, 'full', config, reuse)
            self.assertEqual(len(calls), 1)
            self.assertIn('--no-mirror', calls[0])
            self.assertEqual((source / 'source.mp4').read_bytes(), source_bytes)
            names = ['01-original-captioned.mp4'] + [f'{i:02d}-{v[0]}.mp4' for i, v in enumerate(runner.VARIANTS, 2)]
            self.assertEqual(sorted(p.name for p in (output / 'delivery').iterdir()), names)
            with ZipFile(archive) as packed:
                self.assertEqual(packed.namelist(), names)
                self.assertNotEqual(packed.read(names[0]), source_bytes)
                for name in names[1:]:
                    self.assertEqual(packed.read(name), (reuse / name).read_bytes())
            report = runner.read_json(output / 'reports/01-original-captioned.report.json')
            self.assertTrue(report['subtitles_burned'])
            self.assertEqual(report['speed'], 1.)
            self.assertFalse(report['mirror'])
            self.assertTrue((output / 'reports/source.srt').is_file())

    def test_reuse_rejects_changed_source_subtitles_background_and_parameters(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, backgrounds, _ = self.fixture(root)
            reuse = self.previous_delivery(root, source, backgrounds)
            path = reuse / '02-office-comic-097.report.json'
            baseline = runner.read_json(path)
            changes = [dict(speed=.93), dict(mirror=False), dict(preview=True),
                       dict(mode='preview'), dict(decode_passed=False), dict(style={})]
            bg = deepcopy(baseline['background']); bg['background_sha256'] = 'wrong'
            changes.append(dict(background=bg))
            with patch.object(runner, 'BACKGROUNDS', backgrounds), patch.object(runner, 'probe', side_effect=self.fake_probe):
                self.assertEqual(len(runner.validated_reuse(source, reuse, self.media(53.9))), 3)
                for change in changes:
                    with self.subTest(change=change), self.assertRaises(ValueError):
                        runner.save(path, {**baseline, **change})
                        runner.validated_reuse(source, reuse, self.media(53.9))
                runner.save(path, baseline)
                (reuse / 'source.srt').write_text('changed subtitles')
                with self.assertRaises(ValueError):
                    runner.validated_reuse(source, reuse, self.media(53.9))
                (reuse / 'source.srt').write_bytes((source / 'source.srt').read_bytes())
                (reuse / '01-original.mp4').write_bytes(b'different source')
                with self.assertRaises(ValueError):
                    runner.validated_reuse(source, reuse, self.media(53.9))

    def test_reuse_rejects_wrong_output_subtitle_times(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, backgrounds, _ = self.fixture(root)
            reuse = self.previous_delivery(root, source, backgrounds)
            path = reuse / '02-office-comic-097.srt'
            cues = runner.read_srt(path); cues[0]['end'] += .25; write_srt(cues, path)
            with patch.object(runner, 'BACKGROUNDS', backgrounds), patch.object(runner, 'probe', side_effect=self.fake_probe), self.assertRaises(ValueError):
                runner.validated_reuse(source, reuse, self.media(53.9))

    def test_unclear_phrase_times_follow_speed_and_preview_scope(self):
        source = {'unclear_phrases': [dict(source_start=27.193, source_end=28.093, rendered_start=29.2398)]}
        phrase = runner.retime_review(source, .88, 53.9)['unclear_phrases'][0]
        self.assertAlmostEqual(phrase['rendered_start'], 27.193/.88)
        self.assertTrue(phrase['included_in_output'])
        preview = runner.retime_review(source, .97, 8)['unclear_phrases'][0]
        self.assertFalse(preview['included_in_output'])
        self.assertIsNone(preview['rendered_start'])
        self.assertEqual(source['unclear_phrases'][0]['rendered_start'], 29.2398)


if __name__ == '__main__':
    unittest.main()
