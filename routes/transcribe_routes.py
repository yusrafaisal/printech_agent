"""
Audio transcription route — converts speech to text using Azure Whisper.
"""

import os
import wave
import tempfile
from fastapi import APIRouter, UploadFile, File, Depends
from openai import AzureOpenAI as AzureOpenAIClient

from auth import get_current_user
from config import WHISPER_ENDPOINT, WHISPER_API_KEY, WHISPER_DEPLOYMENT, WHISPER_RATE_PER_MINUTE
from database import record_api_usage

router = APIRouter(tags=["transcribe"])

# ── Whisper client (created once) ──
whisper_client = AzureOpenAIClient(
    azure_endpoint=WHISPER_ENDPOINT,
    api_key=WHISPER_API_KEY,
    api_version="2024-02-01"
)


@router.post("/transcribe")
async def transcribe_audio(
    audio: UploadFile = File(...),
    current_user: dict = Depends(get_current_user)
):
    tmp_input_path = None
    tmp_wav_path = None
    try:
        ext = os.path.splitext(audio.filename)[1] or ".mp4"
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            content = await audio.read()
            tmp.write(content)
            tmp_input_path = tmp.name

        tmp_wav_path = tmp_input_path.replace(ext, ".wav")
        os.system(f'ffmpeg -y -i "{tmp_input_path}" -ar 16000 -ac 1 -c:a pcm_s16le "{tmp_wav_path}" -loglevel quiet')

        with open(tmp_wav_path, "rb") as audio_file:
            transcript = whisper_client.audio.translations.create(
                model=WHISPER_DEPLOYMENT,
                file=audio_file,
            )

        # Track Whisper usage
        try:
            with wave.open(tmp_wav_path, "rb") as wf:
                duration_seconds = wf.getnframes() / wf.getframerate()
            duration_minutes = duration_seconds / 60
            whisper_cost = duration_minutes * WHISPER_RATE_PER_MINUTE
            user_id = current_user.get("user_id")
            if user_id:
                record_api_usage(
                    user_id=user_id,
                    conversation_id=None,
                    agent="whisper",
                    model=WHISPER_DEPLOYMENT,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=whisper_cost,
                )
        except Exception as e:
            print(f"[whisper usage tracking] failed: {e}")

        return {"transcript": transcript.text}

    except Exception as e:
        print(f"TRANSCRIBE ERROR: {e}")
        return {"error": str(e), "transcript": ""}

    finally:
        if tmp_input_path and os.path.exists(tmp_input_path):
            os.unlink(tmp_input_path)
        if tmp_wav_path and os.path.exists(tmp_wav_path):
            os.unlink(tmp_wav_path)