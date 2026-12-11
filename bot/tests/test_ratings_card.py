import dataclasses
import io
from datetime import date

import pytest
from PIL import Image, ImageChops

from ratings_card import (
    CHRISTMAS_THEME,
    DEFAULT_THEME,
    MARGIN,
    SCORE_COLUMN,
    SNOWBANK,
    WIDTH,
    MemberRating,
    RatingsCard,
    render,
    theme_for,
)


def cover(colour=(180, 40, 40)):
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def card(**changes):
    defaults = {
        "album": "Crooked Rain Crooked Rain",
        "artist": "Pavement",
        "year": "1994",
        "styles": "Indie Rock, Lo-Fi",
        "cover": cover(),
        "group": "standard nerds",
        "member_count": 6,
        "ratings": [MemberRating("11to3", 5, "Valt weinig over te zeggen"), MemberRating("balder", 2, None)],
        "non_voters": ["karellefere"],
        "platform_rating": 3.25,
        "voting_closed": True,
    }
    return RatingsCard(**(defaults | changes))


def rendered(ratings_card):
    return Image.open(io.BytesIO(render(ratings_card)))


def test_card_is_a_png_at_full_width():
    image = rendered(card())

    assert image.format == "PNG"
    assert image.width == WIDTH


def test_long_reviews_make_the_card_taller():
    short = rendered(card())
    long = rendered(card(ratings=[MemberRating("balder", 2, "Niet verwonderlijk dat deze luisteraar " * 12)]))

    assert long.height > short.height


def test_card_renders_without_cover_or_platform_rating():
    image = rendered(card(cover=None, platform_rating=None, non_voters=[], voting_closed=False))

    assert image.width == WIDTH


def test_group_average_counts_only_ratings():
    assert card().group_average == 3.5


@pytest.mark.parametrize("day, theme", [
    (date(2026, 12, 14), DEFAULT_THEME),
    (date(2026, 12, 15), CHRISTMAS_THEME),
    (date(2026, 12, 31), CHRISTMAS_THEME),
    (date(2027, 1, 6), CHRISTMAS_THEME),
    (date(2027, 1, 7), DEFAULT_THEME),
    (date(2027, 7, 1), DEFAULT_THEME),
])
def test_christmas_theme_runs_from_mid_december_to_epiphany(day, theme):
    assert theme_for(day, cover=None) == theme


def test_christmas_overrules_the_cover():
    assert theme_for(date(2026, 12, 24), cover((30, 60, 200))) == CHRISTMAS_THEME


def test_outside_the_holidays_the_palette_comes_from_the_cover():
    red, green, blue = theme_for(date(2027, 3, 1), cover((30, 60, 200))).background

    assert blue > green > red


def test_greyscale_cover_gets_a_quiet_accent():
    theme = theme_for(date(2027, 3, 1), cover((128, 128, 128)))

    assert max(theme.accent) - min(theme.accent) < 20


def luminance(rgb):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("colour", [(250, 250, 250), (5, 5, 5), (255, 220, 0), (20, 200, 60), (180, 40, 40)])
def test_cover_palettes_keep_text_readable(colour):
    theme = theme_for(date(2027, 3, 1), cover(colour))

    contrast = (luminance(theme.text) + 0.05) / (luminance(theme.background) + 0.05)
    assert contrast >= 7


def test_card_is_drawn_in_the_theme_colours():
    image = Image.open(io.BytesIO(render(card(), CHRISTMAS_THEME))).convert("RGB")

    _, most_used = max(image.getcolors(WIDTH * image.height))
    assert most_used == CHRISTMAS_THEME.background


def test_snowy_card_rests_on_a_snowbank():
    image = Image.open(io.BytesIO(render(card(), CHRISTMAS_THEME))).convert("RGB")

    assert image.getpixel((WIDTH // 2, image.height - 2)) == SNOWBANK


def test_same_card_gets_the_same_snowfall():
    assert render(card(), CHRISTMAS_THEME) == render(card(), CHRISTMAS_THEME)


def test_snow_keeps_clear_of_text(monkeypatch):
    plain = Image.open(io.BytesIO(render(card(), dataclasses.replace(CHRISTMAS_THEME, snow=False)))).convert("RGB")
    snowy = Image.open(io.BytesIO(render(card(), CHRISTMAS_THEME))).convert("RGB")
    name_line = (SCORE_COLUMN, 0, WIDTH - MARGIN, plain.height - 120)

    differing = ImageChops.difference(plain.crop(name_line), snowy.crop(name_line)).convert("L")
    text_pixels = ImageChops.difference(plain.crop(name_line), Image.new("RGB", differing.size, CHRISTMAS_THEME.background))
    overlap = ImageChops.multiply(differing.point(lambda v: 255 if v else 0),
                                  text_pixels.convert("L").point(lambda v: 255 if v > 60 else 0))
    assert overlap.getbbox() is None
