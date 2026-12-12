"""Turn a timeline's caption words into an ASS subtitle file for FFmpeg."""

STYLES = ("karaoke", "plain")
MAX_WORDS = 7
MAX_PAUSE = 0.6

# ASS colours are &HAABBGGRR.
WHITE, YELLOW, BLACK = "&H00FFFFFF", "&H0000E5FF", "&H00000000"


def group_lines(words, max_chars):
    """Split words into on-screen lines at pauses, sentence ends and length limits."""
    lines, line = [], []
    for word in words:
        if line and (
            len(line) >= MAX_WORDS
            or len(" ".join(w["w"] for w in [*line, word])) > max_chars
            or word["s"] - line[-1]["e"] > MAX_PAUSE
            or line[-1]["w"].endswith((".", "?", "!"))
        ):
            lines.append(line)
            line = []
        line.append(word)
    if line:
        lines.append(line)
    return lines


def timestamp(seconds):
    cs = round(seconds * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def clean(text):
    # Braces and backslashes start ASS override codes.
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def line_text(line, style):
    if style == "plain":
        return " ".join(clean(w["w"]) for w in line)
    # \k is in centiseconds and counts from the line's start, pauses included.
    parts, clock = [], round(line[0]["s"] * 100)
    for i, word in enumerate(line):
        start, end = round(word["s"] * 100), round(word["e"] * 100)
        if start > clock:
            parts.append(f"{{\\k{start - clock}}}")
        space = " " if i else ""
        parts.append(f"{space}{{\\k{max(end - start, 0)}}}{clean(word['w'])}")
        clock = max(end, start)
    return "".join(parts)


def build(captions, width, height):
    style = captions.get("style", "karaoke")
    portrait = height > width
    size = round(width * 0.075) if portrait else round(height * 0.065)
    margin_v = round(height * (0.2 if portrait else 0.07))  # clear of phone UI
    margin_h = round(width * 0.06)
    # Karaoke: words start in SecondaryColour and switch to PrimaryColour.
    primary = YELLOW if style == "karaoke" else WHITE
    events = []
    lines = group_lines(captions["words"], 18 if portrait else 36)
    for i, line in enumerate(lines):
        end = line[-1]["e"] + 0.15
        if i + 1 < len(lines):
            end = min(end, lines[i + 1][0]["s"])  # never stack two lines
        events.append(f"Dialogue: 0,{timestamp(line[0]['s'])},{timestamp(end)},"
                      f"Default,,0,0,0,,{line_text(line, style)}")
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{size},{primary},{WHITE},{BLACK},{BLACK},-1,0,0,0,100,100,0,0,1,{max(size // 14, 2)},0,2,{margin_h},{margin_h},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return header + "\n".join(events) + "\n"
