"""Pinned s2.cpp shared library, used only inside the per-job worker process."""
from __future__ import annotations

import ctypes as C
import os
from pathlib import Path
import platform
import subprocess
import sys

from .cli import PROJECT_DIR


def library_path(root=PROJECT_DIR):
    return root / '.runtime/engines/s2-cpp/native/libs2.dylib'


def build(root, env):
    from .runtimes import python_for, recipes
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise ValueError('Fish Q4 GGUF пока поддерживается в студии только на Mac с Apple Silicon.')
    try:
        subprocess.run(['/usr/bin/xcrun', '--find', 'clang++'], check=True,
                       capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('Для сборки Fish Q4 нужны Apple Command Line Tools. Установите их командой xcode-select --install и повторите установку модели.') from exc
    source = root / '.runtime/sources' / recipes(root)['s2-cpp']['directory']
    folder = library_path(root).parent
    cmake = python_for('s2-cpp', root).parent / 'cmake'
    build_env = dict(env, CC='/usr/bin/clang', CXX='/usr/bin/clang++',
                     CLANG_MODULE_CACHE_PATH=str(root / '.runtime/cache/clang'))
    options = ['-DCMAKE_BUILD_TYPE=Release', '-DS2_METAL=ON',
               '-DS2_BUILD_SHARED_LIBRARIES=ON', '-DBUILD_SHARED_LIBS=OFF',
               '-DGGML_METAL_EMBED_LIBRARY=ON', '-DGGML_OPENMP=OFF',
               '-DGGML_NATIVE=OFF', '-DS2_AUTO_APPLY_LOCAL_PATCHES=OFF']
    # Metal source is embedded and compiled by the driver on first inference.
    # This needs Command Line Tools, not Xcode's optional offline Metal compiler.
    for command in ([str(cmake), '-S', str(source), '-B', str(folder), *options],
                    [str(cmake), '--build', str(folder), '--target', 's2_shared',
                     '--parallel', str(min(4, os.cpu_count() or 1))]):
        subprocess.run(command, env=build_env, cwd=root, check=True,
                       stdout=sys.stderr, stderr=sys.stderr, timeout=1800)
    if not library_path(root).is_file():
        raise ValueError('Сборка движка Fish Q4 не создала библиотеку. Повторите установку.')


def bind(path):
    lib = C.CDLL(str(path))
    ptr, integer, string = C.c_void_p, C.c_int32, C.c_char_p
    signatures = {
        'SetS2LogLevel': ([integer], None),
        'InitializeS2PipelineFromFiles': ([ptr, string, string, integer, integer, integer, C.c_int], C.c_int),
        'InitializeS2GenerateParams': ([ptr, integer, C.c_float, C.c_float, integer, integer, integer, C.c_int], C.c_int),
        'InitializeAudioPromptCodes': ([ptr, integer, string, ptr, C.POINTER(integer)], C.c_int),
        'GetS2AudioBufferDataPointer': ([ptr], C.POINTER(C.c_float)),
        'S2Synthesize': ([ptr, ptr, ptr, ptr, C.POINTER(integer), string, string, string, string, C.POINTER(integer)], C.c_int),
    }
    for name in ['Pipeline', 'GenerateParams', 'AudioBuffer', 'AudioPromptCodes']:
        signatures['AllocS2' + name] = ([C.c_int] if name == 'AudioBuffer' else [], ptr)
        signatures['ReleaseS2' + name] = ([ptr], None)
    for name, (args, result) in signatures.items():
        function = getattr(lib, name)
        function.argtypes, function.restype = args, result
    lib.SetS2LogLevel(0)
    return lib


def probe(root=PROJECT_DIR):
    lib = bind(library_path(root))
    pipeline = lib.AllocS2Pipeline()
    if not pipeline:
        raise ValueError('Не удалось инициализировать движок Fish Q4.')
    lib.ReleaseS2Pipeline(pipeline)


class Voice:
    def __init__(self, lib, model_path: Path, reference: Path, transcript: str, emotion: str):
        self.lib, self.emotion = lib, emotion
        self.handles = {}
        self.transcript = transcript.encode('utf-8')
        self.prompt_length = C.c_int32(0)
        try:
            if not transcript.strip() or not reference.is_file():
                raise ValueError('Для клонирования нужен сохранённый образец с расшифровкой.')
            for name in ['Pipeline', 'GenerateParams', 'AudioBuffer', 'AudioPromptCodes']:
                pointer = getattr(lib, 'AllocS2' + name)(-1) if name == 'AudioBuffer' else getattr(lib, 'AllocS2' + name)()
                if not pointer:
                    raise ValueError('Недостаточно памяти для движка Fish Q4.')
                self.handles[name] = pointer
            # All model layers use Metal; the codec stays on CPU to bound GPU
            # workspaces. s2.cpp allocates KV cache for each bounded text chunk.
            if lib.InitializeS2PipelineFromFiles(self.handles['Pipeline'],
                    os.fsencode(model_path / 's2-pro-q4_k_m.gguf'), os.fsencode(model_path / 'tokenizer.json'),
                    0, 2, -1, 0) != 1:
                raise ValueError('Не удалось загрузить Fish Q4 через Metal. Закройте тяжёлые приложения и проверьте установку модели.')
            threads = min(4, os.cpu_count() or 1)
            if lib.InitializeS2GenerateParams(self.handles['GenerateParams'], 2048, .8, .8, 30, 0, threads, 0) != 1:
                raise ValueError('Не удалось настроить генерацию Fish Q4.')
            # Never accept upstream's fallback to a generic voice on encode failure.
            if lib.InitializeAudioPromptCodes(self.handles['Pipeline'], threads, os.fsencode(reference),
                    self.handles['AudioPromptCodes'], C.byref(self.prompt_length)) != 1 or self.prompt_length.value <= 0:
                raise ValueError('Fish Q4 не смог обработать голосовой образец. Выберите другую запись.')
        except BaseException:
            self.close()
            raise

    def __call__(self, text):
        import numpy as np
        from .worker import EMOTIONS
        prompt = text if text.startswith('[') else f'{EMOTIONS[self.emotion]} {text}'
        count = C.c_int32(0)
        code = self.lib.S2Synthesize(self.handles['Pipeline'], self.handles['GenerateParams'],
            self.handles['AudioBuffer'], self.handles['AudioPromptCodes'], C.byref(self.prompt_length),
            None, self.transcript, prompt.encode('utf-8'), None, C.byref(count))
        if code != 1 or not 0 < count.value <= 44100 * 180:
            raise ValueError('Fish Q4 не завершил озвучку. Попробуйте более короткий текст или другой образец.')
        data = self.lib.GetS2AudioBufferDataPointer(self.handles['AudioBuffer'])
        if not data:
            raise ValueError('Fish Q4 вернул пустую запись.')
        # Copy before the next native call reuses the output buffer.
        yield np.ctypeslib.as_array(data, shape=(count.value,)).copy()

    def close(self):
        for name in reversed(list(self.handles)):
            getattr(self.lib, 'ReleaseS2' + name)(self.handles.pop(name))


def load(model, job, reference, profile):
    from .models import snapshot
    return 44100, Voice(bind(library_path()), snapshot(model), reference,
                        profile['reference_text'], job.get('emotion', 'calm'))
