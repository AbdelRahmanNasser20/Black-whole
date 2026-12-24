"""Public walk-through video per lot, shown under the photos on the lot page.

Files live in the public R2 bucket. Before you add one: crop out signs that name
the venue, remove the sound and the metadata, and export H.264 MP4.
"""
VIDEOS = {  # inventory.lot_id -> public MP4 URL
    "folder:Classico_Ovalback_Columbus_6500":
        "https://pub-4ac6bae8ec024e3aaccf3317c8873840.r2.dev/p/7d12c4d47496dbae/rows-set-up.mp4?v=46e44c79",
}
