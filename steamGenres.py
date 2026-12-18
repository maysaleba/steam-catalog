"""Direct Steam tag matches, not official AppDetails genre assignments."""

# IStoreService/GetTagList, English. Retain source IDs for future remapping.
GENRE_TAGS = {
    9: "Strategy", 19: "Action", 21: "Adventure", 113: "Free to Play",
    122: "RPG", 128: "Massively Multiplayer", 492: "Indie", 493: "Early Access",
    597: "Casual", 599: "Simulation", 699: "Racing", 701: "Sports",
}


def derive_genres(tag_ids):
    """Preserve Steam ranking and omit unknown or duplicate labels."""
    return list(dict.fromkeys(GENRE_TAGS[tag] for tag in tag_ids if tag in GENRE_TAGS))
