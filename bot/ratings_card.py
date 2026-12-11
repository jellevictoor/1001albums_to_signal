"""The ratings summary as an image: cover, group verdict, and every member's rating and review."""
import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / "fonts"

WIDTH = 1080
MARGIN = 72
COVER_SIZE = 260
SCORE_COLUMN = MARGIN + 80
BACKGROUND = (18, 18, 18)
TEXT = (236, 236, 236)
MUTED = (140, 140, 140)
REVIEW = (178, 178, 178)
HAIRLINE = (48, 48, 48)
NEUTRAL_ACCENT = (200, 200, 200)


@dataclass(frozen=True)
class MemberRating:
    member: str
    rating: int
    review: str | None


@dataclass(frozen=True)
class RatingsCard:
    album: str
    artist: str
    year: str
    styles: str
    cover: bytes | None
    group: str
    member_count: int
    ratings: list[MemberRating]  # highest first
    non_voters: list[str]
    platform_rating: float | None
    voting_closed: bool

    @property
    def group_average(self):
        return sum(r.rating for r in self.ratings) / len(self.ratings)


def _font(name, size):
    return ImageFont.truetype(str(FONTS / name), size)


TITLE = _font("Inter-Bold.ttf", 44)
ARTIST = _font("Inter-Regular.ttf", 38)
META = _font("Inter-Regular.ttf", 30)
VERDICT = _font("Inter-Bold.ttf", 150)
LABEL = _font("Inter-Regular.ttf", 30)
SCORE = _font("Inter-Bold.ttf", 64)
NAME = _font("Inter-Medium.ttf", 40)
REVIEW_TEXT = _font("SourceSerif4-It.ttf", 34)


def _accent(cover):
    """The cover's most prominent saturated colour, lifted so it reads on near-black."""
    if cover is None:
        return NEUTRAL_ACCENT
    palette = cover.resize((64, 64)).quantize(colors=8).convert("RGB").getcolors(64 * 64)

    def saturation(rgb):
        return max(rgb) - min(rgb)

    _, rgb = max(palette, key=lambda c: (saturation(c[1]) > 40, c[0] * saturation(c[1])))
    scale = 200 / max(max(rgb), 1)
    return tuple(min(255, int(v * scale)) for v in rgb)


def _wrap(draw, text, font, width):
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=font) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = word
    return lines + [line] if line else lines


class _Canvas:
    """Draws top to bottom; `y` is the next free line."""

    def __init__(self):
        self.image = Image.new("RGB", (WIDTH, 6000), BACKGROUND)
        self.draw = ImageDraw.Draw(self.image)
        self.y = MARGIN

    def text(self, x, text, font, fill, dy=0):
        self.draw.text((x, self.y + dy), text, font=font, fill=fill)

    def hairline(self):
        self.draw.line((MARGIN, self.y, WIDTH - MARGIN, self.y), fill=HAIRLINE, width=2)
        self.y += 32

    def png(self):
        buffer = io.BytesIO()
        self.image.crop((0, 0, WIDTH, self.y + MARGIN - 20)).save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()


def _header(canvas, card, cover):
    text_x = MARGIN
    if cover is not None:
        canvas.image.paste(cover.resize((COVER_SIZE, COVER_SIZE), Image.LANCZOS), (MARGIN, canvas.y))
        text_x = MARGIN + COVER_SIZE + 44
    width = WIDTH - text_x - MARGIN
    dy = 6
    for line in _wrap(canvas.draw, card.album, TITLE, width):
        canvas.text(text_x, line, TITLE, TEXT, dy)
        dy += 54
    canvas.text(text_x, card.artist, ARTIST, TEXT, dy + 6)
    meta = " · ".join(part for part in (card.year, card.styles) if part)
    for line in _wrap(canvas.draw, meta, META, width):
        canvas.text(text_x, line, META, MUTED, dy + 66)
        dy += 40
    canvas.y += max(COVER_SIZE if cover is not None else 0, dy + 66) + 64


def _verdict(canvas, card, accent):
    average = f"{card.group_average:.1f}"
    canvas.text(MARGIN - 6, average, VERDICT, accent)
    x = MARGIN + canvas.draw.textlength(average, font=VERDICT) + 36
    voted = f"{card.group} · {len(card.ratings)} of {card.member_count} voted"
    canvas.text(x, voted, LABEL, TEXT, 34)
    details = []
    if card.platform_rating is not None:
        details.append(f"1001albums rating {card.platform_rating:.2f}")
    if card.voting_closed:
        details.append("closed after 30 days")
    canvas.text(x, " · ".join(details), LABEL, MUTED, 78)
    canvas.y += 190


def _rating_row(canvas, rating, accent):
    canvas.hairline()
    canvas.text(MARGIN, str(rating.rating), SCORE, accent, -8)
    canvas.text(SCORE_COLUMN, rating.member, NAME, TEXT, 6)
    canvas.y += 62
    if rating.review:
        for line in _wrap(canvas.draw, rating.review.strip(), REVIEW_TEXT, WIDTH - SCORE_COLUMN - MARGIN):
            canvas.text(SCORE_COLUMN, line, REVIEW_TEXT, REVIEW)
            canvas.y += 46
        canvas.y += 10
    canvas.y += 22


def _non_voter_row(canvas, member):
    canvas.hairline()
    canvas.text(MARGIN + 8, "–", SCORE, MUTED, -8)
    canvas.text(SCORE_COLUMN, f"{member}  ·  didn't listen", NAME, MUTED, 6)
    canvas.y += 84


def render(card):
    """PNG bytes of the ratings card."""
    cover = Image.open(io.BytesIO(card.cover)).convert("RGB") if card.cover else None
    accent = _accent(cover)
    canvas = _Canvas()
    _header(canvas, card, cover)
    _verdict(canvas, card, accent)
    for rating in card.ratings:
        _rating_row(canvas, rating, accent)
    for member in card.non_voters:
        _non_voter_row(canvas, member)
    return canvas.png()
