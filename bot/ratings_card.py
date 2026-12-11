"""The ratings summary as an image: cover, group verdict, and every member's rating and review."""
import colorsys
import io
import math
import random
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / "fonts"

WIDTH = 1080
MARGIN = 72
COVER_SIZE = 260
SCORE_COLUMN = MARGIN + 80
LIGHTS_BAND = 90


@dataclass(frozen=True)
class Theme:
    background: tuple
    text: tuple
    muted: tuple
    review: tuple
    hairline: tuple
    accent: tuple
    fairy_lights: bool = False
    snow: bool = False


# For a card without cover; otherwise the palette comes from the cover
DEFAULT_THEME = Theme(
    background=(18, 18, 18), text=(236, 236, 236), muted=(140, 140, 140), review=(178, 178, 178),
    hairline=(48, 48, 48), accent=(200, 200, 200),
)
CHRISTMAS_THEME = Theme(
    background=(14, 36, 27), text=(245, 238, 222), muted=(146, 168, 152), review=(206, 214, 198),
    hairline=(36, 62, 48), accent=(222, 178, 86), fairy_lights=True, snow=True,
)
WIRE = (64, 88, 74)
BULBS = [(204, 62, 66), (232, 188, 92), (246, 234, 204), (96, 168, 118)]
SNOW = (240, 244, 246)
SNOWBANK = (226, 234, 238)
SNOWBANK_SHADE = (196, 210, 216)
SNOWBANK_HEIGHT = 56
FLAKES_PER_MEGAPIXEL = 120
CLEARANCE = 8  # px of open sky kept around text and the cover


def _hls(hue, lightness, saturation):
    return tuple(round(v * 255) for v in colorsys.hls_to_rgb(hue, lightness, saturation))


def cover_theme(cover):
    """Background: the cover's dominant hue, very dark. Accent: its most vivid colour, kept in check.

    Text and lines carry a trace of the background hue so everything belongs together.
    A greyscale cover gets a quiet blue-grey with an off-white accent.
    """
    palette = Image.open(io.BytesIO(cover)).convert("RGB").resize((64, 64)).quantize(colors=8)
    colours = [(count, colorsys.rgb_to_hls(*(v / 255 for v in rgb)))
               for count, rgb in palette.convert("RGB").getcolors(64 * 64)]
    _, (hue, _, saturation) = max(colours, key=lambda c: c[0])
    _, (vivid_hue, vivid_lightness, vivid_saturation) = max(colours, key=lambda c: c[1][2] * (0.3 + c[0] / 4096))
    if saturation < 0.12:
        hue, saturation = vivid_hue if vivid_saturation > 0.2 else 0.62, 0.15
    tint = min(saturation, 0.45)
    accent = (232, 228, 220)
    if vivid_saturation > 0.2:
        accent = _hls(vivid_hue, min(max(vivid_lightness, 0.58), 0.66), min(max(vivid_saturation, 0.5), 0.68))
    return Theme(
        background=_hls(hue, 0.10, tint),
        text=_hls(hue, 0.93, 0.25),
        muted=_hls(hue, 0.62, 0.12),
        review=_hls(hue, 0.77, 0.12),
        hairline=_hls(hue, 0.19, tint * 0.7),
        accent=accent,
    )


def theme_for(day, cover):
    """Christmas from 15 December up to and including Epiphany (6 January); otherwise the cover's colours."""
    if (day.month == 12 and day.day >= 15) or (day.month == 1 and day.day <= 6):
        return CHRISTMAS_THEME
    if cover is None:
        return DEFAULT_THEME
    return cover_theme(cover)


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

    def __init__(self, theme):
        self.theme = theme
        self.image = Image.new("RGB", (WIDTH, 6000), theme.background)
        self.draw = ImageDraw.Draw(self.image)
        self.y = MARGIN
        self.occupied = []  # boxes snow must stay out of

    def text(self, x, text, font, fill, dy=0):
        self.draw.text((x, self.y + dy), text, font=font, fill=fill)
        self.occupied.append(self.draw.textbbox((x, self.y + dy), text, font=font))

    def is_clear(self, x, y, radius):
        reach = radius + CLEARANCE
        return not any(left - reach <= x <= right + reach and top - reach <= y <= bottom + reach
                       for left, top, right, bottom in self.occupied)

    def hairline(self):
        self.draw.line((MARGIN, self.y, WIDTH - MARGIN, self.y), fill=self.theme.hairline, width=2)
        self.y += 32

    @property
    def height(self):
        return self.y + MARGIN - 20

    def png(self):
        buffer = io.BytesIO()
        self.image.crop((0, 0, WIDTH, self.height)).save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()


def _header(canvas, card, cover):
    text_x = MARGIN
    if cover is not None:
        canvas.image.paste(cover.resize((COVER_SIZE, COVER_SIZE), Image.LANCZOS), (MARGIN, canvas.y))
        canvas.occupied.append((MARGIN, canvas.y, MARGIN + COVER_SIZE, canvas.y + COVER_SIZE))
        text_x = MARGIN + COVER_SIZE + 44
    width = WIDTH - text_x - MARGIN
    dy = 6
    for line in _wrap(canvas.draw, card.album, TITLE, width):
        canvas.text(text_x, line, TITLE, canvas.theme.text, dy)
        dy += 54
    canvas.text(text_x, card.artist, ARTIST, canvas.theme.text, dy + 6)
    meta = " · ".join(part for part in (card.year, card.styles) if part)
    for line in _wrap(canvas.draw, meta, META, width):
        canvas.text(text_x, line, META, canvas.theme.muted, dy + 66)
        dy += 40
    canvas.y += max(COVER_SIZE if cover is not None else 0, dy + 66) + 64


def _verdict(canvas, card, accent):
    average = f"{card.group_average:.1f}"
    canvas.text(MARGIN - 6, average, VERDICT, accent)
    x = MARGIN + canvas.draw.textlength(average, font=VERDICT) + 36
    voted = f"{card.group} · {len(card.ratings)} of {card.member_count} voted"
    canvas.text(x, voted, LABEL, canvas.theme.text, 34)
    details = []
    if card.platform_rating is not None:
        details.append(f"1001albums rating {card.platform_rating:.2f}")
    if card.voting_closed:
        details.append("closed after 30 days")
    canvas.text(x, " · ".join(details), LABEL, canvas.theme.muted, 78)
    canvas.y += 190


def _rating_row(canvas, rating, accent):
    canvas.hairline()
    canvas.text(MARGIN, str(rating.rating), SCORE, accent, -8)
    canvas.text(SCORE_COLUMN, rating.member, NAME, canvas.theme.text, 6)
    canvas.y += 62
    if rating.review:
        for line in _wrap(canvas.draw, rating.review.strip(), REVIEW_TEXT, WIDTH - SCORE_COLUMN - MARGIN):
            canvas.text(SCORE_COLUMN, line, REVIEW_TEXT, canvas.theme.review)
            canvas.y += 46
        canvas.y += 10
    canvas.y += 22


def _non_voter_row(canvas, member):
    canvas.hairline()
    canvas.text(MARGIN + 8, "–", SCORE, canvas.theme.muted, -8)
    canvas.text(SCORE_COLUMN, f"{member}  ·  didn't listen", NAME, canvas.theme.muted, 6)
    canvas.y += 84


def _fairy_lights(canvas):
    """A string of bulbs hanging in shallow swags across the top edge."""
    swags, sag, top = 4, 26, 24
    span = WIDTH / swags
    bulb = 0
    for swag in range(swags):
        x0 = swag * span
        points = [(x0 + span * t / 40, top + sag * 4 * (t / 40) * (1 - t / 40)) for t in range(41)]
        canvas.draw.line(points, fill=WIRE, width=3)
        for t in (8, 20, 32):
            x, y = points[t]
            canvas.draw.rectangle((x - 4, y, x + 4, y + 7), fill=WIRE)
            canvas.draw.ellipse((x - 8, y + 6, x + 8, y + 28), fill=BULBS[bulb % len(BULBS)])
            bulb += 1
    canvas.y += LIGHTS_BAND - MARGIN + 40


def _blend(colour, over, alpha):
    return tuple(round(c + (o - c) * alpha) for c, o in zip(colour, over))


def _snowfall(canvas, seed):
    """Flakes in the open sky around the content: mostly small and faint, now and then a bigger one.

    Seeded per album, so a card always gets the same snow.
    """
    flakes = random.Random(seed)
    bottom = canvas.height - SNOWBANK_HEIGHT - 24  # above the drift's highest crest
    for _ in range(WIDTH * bottom * FLAKES_PER_MEGAPIXEL // 1_000_000):
        x, y = flakes.uniform(0, WIDTH), flakes.uniform(LIGHTS_BAND, bottom)
        radius = flakes.choice([1.5, 1.5, 2, 2, 2.5, 3, 3.5, 4.5])
        alpha = min(0.85, 0.12 * radius + flakes.uniform(0, 0.2))
        if not canvas.is_clear(x, y, radius):
            continue
        colour = _blend(canvas.theme.background, SNOW, alpha)
        canvas.draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=colour)


def _snowbank(canvas):
    """A soft drift along the bottom edge, with a darker crest line for depth."""
    canvas.y += SNOWBANK_HEIGHT - 24
    bottom = canvas.height
    crest = [(x, bottom - SNOWBANK_HEIGHT + 14 * math.sin(x / 150) + 6 * math.sin(x / 53 + 1.3))
             for x in range(0, WIDTH + 8, 8)]
    canvas.draw.polygon([*crest, (WIDTH, bottom), (0, bottom)], fill=SNOWBANK)
    canvas.draw.line(crest, fill=SNOWBANK_SHADE, width=3)


def render(card, theme=DEFAULT_THEME):
    """PNG bytes of the ratings card."""
    cover = Image.open(io.BytesIO(card.cover)).convert("RGB") if card.cover else None
    accent = theme.accent
    canvas = _Canvas(theme)
    if theme.fairy_lights:
        _fairy_lights(canvas)
    _header(canvas, card, cover)
    _verdict(canvas, card, accent)
    for rating in card.ratings:
        _rating_row(canvas, rating, accent)
    for member in card.non_voters:
        _non_voter_row(canvas, member)
    if theme.snow:
        _snowbank(canvas)
        _snowfall(canvas, seed=f"{card.artist} – {card.album}")
    return canvas.png()
