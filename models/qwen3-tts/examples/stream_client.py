"""Create a streaming task and consume ordered PCM chunks from the local API."""
import argparse
import base64
import json
import sys

import requests


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("text", help="要合成的文本")
    parser.add_argument("--speaker", default="Serena")
    parser.add_argument("--language", default="Chinese")
    parser.add_argument("--base-url", default="http://127.0.0.1:8008")
    args = parser.parse_args()

    response = requests.post(f"{args.base_url}/tts/stream", json={
        "text": args.text, "speaker": args.speaker, "language": args.language,
    }, timeout=10)
    response.raise_for_status()
    task = response.json()
    print(f"任务 ID：{task['task_id']}", flush=True)
    with requests.get(args.base_url + task["stream_url"], stream=True, timeout=(10, None)) as stream:
        stream.raise_for_status()
        terminal = False
        for line in stream.iter_lines():
            if not line:
                continue
            event = json.loads(line)
            if event["type"] == "audio":
                pcm = base64.b64decode(event["audio_base64"])
                # 在此将 pcm 送入音频播放器；格式为单声道 16 位小端 PCM。
                print(f"收到第 {event['sequence']} 段：{len(pcm)} 字节，{event['sample_rate']} Hz", flush=True)
            elif event["type"] == "completed":
                print(f"已完成，WAV 下载地址：{args.base_url}{event['audio_url']}", flush=True)
                terminal = True
            elif event["type"] == "error":
                raise RuntimeError(event["error"])
        if not terminal:
            raise RuntimeError("连接意外中断，请按已接收的下一段序号重新连接")


if __name__ == "__main__":
    try:
        main()
    except (requests.RequestException, RuntimeError) as exc:
        print(f"流式任务失败：{exc}", file=sys.stderr)
        sys.exit(1)
