"""Make one cartoon Reel in both picture styles (drawn + AI) so they can be compared.
Runs on GitHub Actions (workflow "Cartoon sample"); writes samples/cartoon_drawn.mp4, samples/cartoon_ai.mp4
and a preview strip for each."""
import json, os, subprocess, tempfile
from pathlib import Path

import make_video as mv
import cartoon

TOPIC = os.environ.get("TOPIC") or "Slow website se customer bhaag jaate hain - speed kaise badhaye"

STORY_PROMPT = """You write a 25-35 second cartoon Instagram Reel / YouTube Short for "Rama Tech Ultimate", a website
and digital marketing agency in India. The viewer is an ordinary Indian small business owner or smartphone user
scrolling for fun. Tell ONE relatable little story with characters, like a comic strip, about this topic:
{topic}

Make 4 or 5 scenes. Scene 1 is the hook (a funny or painful problem the viewer recognises), the middle scenes show
the cause and the simple fix, the last scene shows the happy result. Each scene has:
- setting: one of shop, street, office, home, market
- left: one of shopkeeper, uncle, customer, aunty, expert, student, thief, police
- right: one of shopkeeper, uncle, customer, aunty, expert, student, thief, police, website, phone, laptop
  (website/phone/laptop are cute objects with faces - use them to show the website's feelings)
- mood_left, mood_right: one of happy, sad, angry, shocked, worried
- speaker: left or right (who says the bubble)
- bubble: what the speaker says, Hinglish in Latin script, max 7 words, funny and natural
- caption: big on-screen headline for the scene, Hinglish in Latin script, max 6 words
- say: narration for this scene, ONE Hindi sentence in Devanagari, max 14 words (keep English tech words in Latin)
- image_prompt: English, 15-25 words for an illustrator: who is in the scene, where, doing what, with what emotion,
  Indian context. No text or letters in the picture.
Also: cta_text (Hinglish Latin, max 6 words, e.g. "Comment karo: CHECK"), cta_say (one short Hindi sentence asking
to comment and follow), title (English or Hinglish, max 60 chars), yt_title (curiosity hook + " | " + search phrase,
max 70 chars, Hinglish Latin), ig_caption (2-3 short Hinglish lines + a question), hashtags (6 relevant, with #).
Accuracy matters: only real, current, widely known facts. Return only JSON with keys
title, yt_title, ig_caption, hashtags, scenes, cta_text, cta_say."""


def make_story(topic):
    story = mv._gemini_json(STORY_PROMPT.format(topic=topic), temp=0.9)
    if not story or not story.get("scenes"):
        raise RuntimeError("Gemini story failed")
    story["scenes"] = story["scenes"][:5]
    return story


def voice(story, work):
    lines = [s.get("say") or s.get("caption", "") for s in story["scenes"]] + [story.get("cta_say") or "Follow kijiye!"]
    parts = mv.speak_all(lines, work, "cartoon")
    audio, starts, _caps, total = mv.join_audio(parts, work, "cartoonA")
    ends = starts[1:] + [total]
    durs = [max(1.6, e - s) for s, e in zip(starts, ends)]
    # the CTA line plays over the last scene + end card: fold it into the last scene
    scene_durs = durs[:-1]
    scene_durs[-1] += durs[-1] - 1.2
    scene_durs[0] += starts[0]
    return audio, scene_durs


def preview(video, out):
    total = mv.duration(video)
    pics = []
    for k, frac in enumerate((0.08, 0.35, 0.6, 0.85)):
        p = out.with_name(out.stem + f"_{k}.png")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{total * frac:.2f}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale=360:-1", str(p)], check=True)
        pics.append(p)
    args = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error"]
    for p in pics:
        args += ["-i", str(p)]
    subprocess.run(args + ["-filter_complex", f"hstack=inputs={len(pics)}", str(out)], check=True)
    for p in pics:
        p.unlink()


def main():
    work = Path(tempfile.mkdtemp())
    out = Path("samples")
    out.mkdir(exist_ok=True)
    story = make_story(TOPIC)
    print(json.dumps(story, ensure_ascii=False, indent=1)[:3000])
    audio, durs = voice(story, work)
    music = sorted(Path("assets/music").glob("*.mp3"))
    music = music[0] if music else None
    for mode in ("drawn", "ai"):
        v = out / f"cartoon_{mode}.mp4"
        cartoon.render(story, durs, audio, v, work, mode=mode, music=music)
        preview(v, out / f"cartoon_{mode}.jpg")
        print(mode, "->", v, f"{mv.duration(v):.1f}s")
    (out / "story.json").write_text(json.dumps(story, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
