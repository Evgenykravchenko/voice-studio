import ctypes as C
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from voice_cloner import s2_gguf, runtimes, models, runtime_worker


class NativeFixture:
    def __init__(self, *, initialize=1, encode=1, synthesize=1):
        self.released = []
        self.prompts = []
        self.data = (C.c_float * 4)(.1, -.2, .3, -.4)
        self.initialize, self.encode, self.synthesize = initialize, encode, synthesize
        self.next_handle = 0

    def __getattr__(self, name):
        if name.startswith('AllocS2'):
            def allocate(*args):
                self.next_handle += 1
                return self.next_handle
            return allocate
        if name.startswith('ReleaseS2'):
            return lambda handle: self.released.append(handle)
        raise AttributeError(name)

    def InitializeS2PipelineFromFiles(self, *args):
        self.load_args = args
        return self.initialize

    def InitializeS2GenerateParams(self, *args):
        return 1

    def InitializeAudioPromptCodes(self, pipeline, threads, reference, codes, length):
        length._obj.value = 12
        return self.encode

    def S2Synthesize(self, pipeline, params, output, codes, length, reference, transcript, text, path, count):
        self.prompts.append((reference, transcript, text))
        count._obj.value = 4
        return self.synthesize

    def GetS2AudioBufferDataPointer(self, output):
        return self.data


class S2GgufTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.reference = self.root / 'reference.wav'
        self.reference.touch()

    def tearDown(self):
        self.temp.cleanup()

    def voice(self, lib, emotion='whisper'):
        return s2_gguf.Voice(lib, self.root, self.reference, 'Образец речи.', emotion)

    def test_clones_reference_once_preserves_explicit_tags_and_copies_native_audio(self):
        lib = NativeFixture()
        voice = self.voice(lib)
        try:
            first = next(voice('Тихая фраза.'))
            lib.data[0] = .9
            next(voice('[laughing] Ещё одна фраза.'))
            self.assertAlmostEqual(.1, first[0])
            self.assertEqual((None, 'Образец речи.'.encode(), '[whisper] Тихая фраза.'.encode()), lib.prompts[0])
            self.assertEqual('[laughing] Ещё одна фраза.'.encode(), lib.prompts[1][2])
            self.assertEqual((0, 2, -1, 0), lib.load_args[-4:])
        finally:
            voice.close()
        self.assertEqual([4, 3, 2, 1], lib.released)
        voice.close()
        self.assertEqual(4, len(lib.released))

    def test_failed_reference_never_silently_generates_a_different_voice(self):
        lib = NativeFixture(encode=-1)
        with self.assertRaisesRegex(ValueError, 'образец'):
            self.voice(lib)
        self.assertEqual([], lib.prompts)
        self.assertEqual([4, 3, 2, 1], lib.released)

    def test_partial_native_load_failure_releases_all_allocated_handles(self):
        lib = NativeFixture(initialize=0)
        with self.assertRaisesRegex(ValueError, 'Metal'):
            self.voice(lib)
        self.assertEqual([4, 3, 2, 1], lib.released)

    def test_native_failure_and_empty_outputs_are_not_success(self):
        lib = NativeFixture(synthesize=-1)
        voice = self.voice(lib)
        try:
            with self.assertRaisesRegex(ValueError, 'не завершил'):
                next(voice('Проверка.'))
        finally:
            voice.close()

    def test_missing_transcript_is_rejected_before_loading_weights(self):
        lib = NativeFixture()
        with self.assertRaisesRegex(ValueError, 'расшифровкой'):
            s2_gguf.Voice(lib, self.root, self.reference, ' ', 'calm')
        self.assertEqual(0, lib.next_handle)

    def test_installed_weights_require_a_built_current_native_runtime(self):
        (self.root / 'engines').mkdir()
        (self.root / 'engines/s2-cpp.lock').write_text('pinned')
        adapter=self.root/'src/voice_cloner/s2_gguf.py'
        adapter.parent.mkdir(parents=True)
        adapter.write_text('pinned adapter and build recipe')
        binary = runtimes.python_for('s2-cpp', self.root)
        binary.parent.mkdir(parents=True)
        binary.touch()
        (binary.parent.parent / 'pyvenv.cfg').write_text('home = ' + str(binary.parent))
        (binary.parent.parent / 'ready.json').write_text('{"lock":"' + runtimes.signature('s2-cpp', self.root) + '"}')
        self.assertFalse(runtimes.ready('s2-cpp', self.root))
        library = s2_gguf.library_path(self.root)
        library.parent.mkdir()
        library.touch()
        self.assertTrue(runtimes.ready('s2-cpp', self.root))
        (self.root / 'engines/s2-cpp.lock').write_text('updated')
        self.assertFalse(runtimes.ready('s2-cpp', self.root))

    def test_build_uses_local_cmake_and_embeds_metal_without_optional_global_tools(self):
        lib = s2_gguf.library_path(self.root)
        def run(command, **kwargs):
            if '--build' in command:
                lib.parent.mkdir(parents=True)
                lib.touch()
        with patch.object(s2_gguf.sys, 'platform', 'darwin'), patch.object(s2_gguf.platform, 'machine', return_value='arm64'), \
             patch.object(runtimes, 'recipes', return_value={'s2-cpp': {'directory': 'source'}}), \
             patch.object(s2_gguf.subprocess, 'run', side_effect=run) as process:
            s2_gguf.build(self.root, runtimes.environment(self.root))
        configure = process.call_args_list[1]
        self.assertTrue(configure.args[0][0].startswith(str(self.root)))
        self.assertIn('-DS2_METAL=ON', configure.args[0])
        self.assertIn('-DGGML_METAL_EMBED_LIBRARY=ON', configure.args[0])
        self.assertEqual(self.root, configure.kwargs['cwd'])

    def test_worker_applies_pause_and_closes_native_voice_on_success_and_failure(self):
        model = models.model_for('fish-s2-pro-q4-gguf')
        for fail in [False, True]:
            calls = []
            class Voice:
                closed = False
                def __call__(self, text):
                    calls.append(text)
                    if fail:
                        raise ValueError('native failure')
                    yield np.ones(441, dtype=np.float32) * .1
                def close(self): self.closed = True
            voice = Voice()
            job = {'id': 'qa', 'modelId': model['id'], 'voiceId': 'qa', 'text': 'Первое. [pause:0.5] Второе.', 'seed': 42}
            with patch.object(runtime_worker, 'ready', return_value=True), \
                 patch.object(runtime_worker, '_load_profile', return_value=({'reference_text': 'Образец.'}, self.reference)), \
                 patch('voice_cloner.synthesis.load', return_value=(44100, voice)), \
                 patch.object(runtime_worker, 'emit'), patch.object(runtime_worker, 'save_audio') as save:
                if fail:
                    with self.assertRaisesRegex(ValueError, 'native failure'):
                        runtime_worker.generate(job)
                else:
                    runtime_worker.generate(job)
                    self.assertEqual(441 * 2 + 22050, len(save.call_args.args[1]))
                    self.assertEqual(['Первое.', 'Второе.'], calls)
            self.assertTrue(voice.closed)


if __name__ == '__main__':
    unittest.main()
