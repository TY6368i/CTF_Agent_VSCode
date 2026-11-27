import io
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event

from PIL import Image

from desktop_agent.ctf_images import prepare_images
from desktop_agent.folder_workspace import FolderWorkspace
from desktop_agent.folder_agent import FolderAgent


def image_bytes(format='PNG', color='red'):
    stream = io.BytesIO()
    Image.new('RGB', (24, 16), color).save(stream, format=format)
    return stream.getvalue()


class ImageAttachmentTests(unittest.TestCase):
    def test_selected_photo_reaches_snapshot_and_read_is_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photo = root / 'screen.png'
            photo.write_bytes(image_bytes())
            (root / 'unrelated.png').write_bytes(image_bytes(color='blue'))
            workspace = FolderWorkspace(photo, Event())
            images, errors = prepare_images(workspace, [photo], root / 'run', Event())
            self.assertEqual(errors, [])
            self.assertEqual(len(images), 1)
            self.assertEqual(images[0]['source'], 'screen.png')
            self.assertTrue(Path(images[0]['snapshot']).is_file())
            self.assertEqual(images[0]['format'], 'PNG')
            self.assertEqual(workspace.read('screen.png')['kind'], 'image_metadata_no_ocr')
            self.assertNotIn('unrelated.png', str(images))
            self.assertNotIn('89 50 4e 47', workspace.read('screen.png')['text'])

    def test_explicitly_selected_flag_named_photo_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photo = root / 'flag.png'
            photo.write_bytes(image_bytes())
            images, errors = prepare_images(None, [photo], root / 'run', Event())
            self.assertEqual(errors, [])
            self.assertEqual([row['source'] for row in images], ['flag.png'])

    def test_explicit_photos_take_priority_over_folder_and_total_is_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'challenge'
            folder.mkdir()
            for name in ('a.png', 'b.png', 'c.png'):
                (folder / name).write_bytes(image_bytes())
            extra = root / 'extra.jpg'
            extra.write_bytes(image_bytes('JPEG'))
            images, errors = prepare_images(FolderWorkspace(folder, Event()),
                                             [extra], root / 'run', Event())
            self.assertEqual(errors, [])
            self.assertEqual([row['source'] for row in images], ['extra.jpg', 'a.png'])
            with self.assertRaisesRegex(ValueError, '최대 2개'):
                prepare_images(None, [extra, extra, extra], root / 'too-many', Event())

    def test_gif_and_webp_are_normalised_without_exif_or_extra_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gif = root / 'animation.gif'
            frames = [Image.new('RGB', (8, 8), color) for color in ('red', 'blue')]
            frames[0].save(gif, save_all=True, append_images=frames[1:], duration=100, loop=0)
            webp = root / 'photo.webp'
            webp.write_bytes(image_bytes('WEBP'))
            images, errors = prepare_images(None, [gif, webp], root / 'run', Event())
            self.assertEqual(errors, [])
            self.assertEqual([row['format'] for row in images], ['PNG', 'PNG'])
            self.assertTrue(images[0]['first_frame_only'])
            for row in images:
                with Image.open(row['snapshot']) as image:
                    self.assertEqual(image.format, 'PNG')

    def test_invalid_explicit_photo_fails_before_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / 'bad.png'
            bad.write_bytes(b'not a photo')
            with self.assertRaisesRegex(ValueError, '손상'):
                prepare_images(None, [bad], root / 'run', Event())

    def test_folder_agent_passes_actual_snapshot_to_planner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photo = root / 'screen.png'
            photo.write_bytes(image_bytes())
            seen = []

            class Planner:
                def request_json(self, prompt, schema, folder, stop, *, images=()):
                    req = json.loads((folder / 'request.json').read_text(encoding='utf-8'))
                    seen.append((req, images))
                    done = bool(req['history'])
                    return {'schema': 'folder-plan/v1', 'session_id': req['session_id'],
                            'request_id': req['request_id'], 'action': 'done' if done else 'read',
                            'reason': '사진 자료 확인', 'path': '' if done else 'screen.png',
                            'offset': 0, 'argv': [], 'cwd': '', 'timeout_seconds': 1,
                            'evidence': [req['history'][0]['id']] if done else []}

            agent = FolderAgent(photo, Planner(), lambda: self.fail('No Kali needed'), Event(),
                                root / 'run', {'max_plans': 3, 'max_actions': 2})
            result = agent.run('사진 크기를 확인해 줘')
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(len(seen), 2)
            self.assertEqual(len(seen[0][1]), 1)
            self.assertTrue(Path(seen[0][1][0]).is_file())
            self.assertEqual(seen[0][0]['images'][0]['width'], 24)


if __name__ == '__main__':
    unittest.main()
