"""On-demand local Windows speech; clips are keyed by their text and voice profile."""
from hashlib import sha256
import json
from pathlib import Path
import os
import subprocess
import threading
import uuid

SCRIPT = r'''
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$request=$env:EDUCATOR_LOCAL_SPEECH_REQUEST | ConvertFrom-Json
$speech=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
  $voice=$speech.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'en-*' } | Select-Object -First 1
  if (!$voice) { throw 'No English voice installed' }
  $speech.SelectVoice($voice.VoiceInfo.Name)
  $speech.SetOutputToWaveFile($request.path)
  $speech.Speak([string]$request.text)
} finally { $speech.Dispose() }
'''


class EnglishAudio:
    def __init__(self, root):
        self.folder = Path(root) / 'english-audio'
        self.lock = threading.Lock()

    def clip(self, text):
        if os.name != 'nt' or not 1 <= len(text) <= 600:
            raise ValueError('本机朗读不可用')
        self.folder.mkdir(exist_ok=True)
        key = sha256(('windows-sapi-v1\0'+text).encode()).hexdigest()
        destination = self.folder / f'{key}.wav'
        with self.lock:
            if not destination.is_file():
                temp = self.folder / (uuid.uuid4().hex + '.wav')
                settings = dict(os.environ, EDUCATOR_LOCAL_SPEECH_REQUEST=json.dumps({'text':text, 'path':str(temp)}))
                try:
                    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',SCRIPT],
                                   env=settings, check=True, timeout=20, capture_output=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                    if not temp.is_file() or not 44 < temp.stat().st_size <= 8*1024*1024:
                        raise ValueError('朗读音频不可用')
                    temp.replace(destination)
                except (OSError, subprocess.SubprocessError):
                    raise ValueError('本机没有可用的英文朗读语音') from None
                finally:
                    temp.unlink(missing_ok=True)
        return destination.read_bytes()
