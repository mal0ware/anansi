# anansi demo

Run from a clone of the repo. The video is *Sintel*, the Blender Foundation's open movie.

![A recorded terminal session](demo.gif)

```
$ ./anansi search -n 3 "Sintel Blender open movie"
1. Sintel - Open Movie by Blender Foundation — Blender · 14:48 · 5,883,453 views
   https://www.youtube.com/watch?v=eRsGyueVLvQ
2. Sintel (2010) | Full Animated Short Film | Fantasy Adventure | Blender Studio — Manga dol  · 14:49 · 2,680 views
   https://www.youtube.com/watch?v=YiRPZbGrduQ
3. Short Film Sintel 3D Movie : HD Blender Video Animation — Creative Videos · 14:49 · 1,477,612 views
   https://www.youtube.com/watch?v=LSHLg4hEVZ8
```

```
$ ./anansi fetch --out notes "https://www.youtube.com/watch?v=eRsGyueVLvQ"
anansi: fetching 1 video(s)…
anansi: 1/1 fetched
✓ Sintel - Open Movie by Blender Foundation — Blender [14:48]
  notes/Sintel - Open Movie by Blender Foundation [eRsGyueVLvQ].txt
```

```
$ head -n 9 notes/Sintel*.txt
================================================================================
TITLE:    Sintel - Open Movie by Blender Foundation
CHANNEL:  Blender
DATE:     2010-09-30
DURATION: 14:48
VIEWS:    5883453    LIKES: 77438
URL:      https://www.youtube.com/watch?v=eRsGyueVLvQ
TAGS:     Durian, Blender, open source, 3d, animation, open content, sintel
CHAPTERS: [0:00] Introduction | [1:33] The quest for the dragon | [7:13] The shaman's revelation | [12:25] Conclusion and credits
```

The rest of each file is the description and the timestamped transcript. View counts change.
