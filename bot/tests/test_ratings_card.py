import io

from PIL import Image

from ratings_card import WIDTH, MemberRating, RatingsCard, render


def cover():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (180, 40, 40)).save(buffer, format="JPEG")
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
