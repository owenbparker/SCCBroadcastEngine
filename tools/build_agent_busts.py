"""Makes web/agents/bust/<Agent>.png: each VALORANT agent from the waist up,
cut from the VALORANT HUD's agent select portraits, for a player with no
headshot in the Teams tab whose most played agent is picked (the lineup
graphics show it where the headshot would be).

    python tools/build_agent_busts.py
"""

import os

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "apps", "valhud", "web", "select", "Resources", "Agentes")
OUT = os.path.join(HERE, "..", "apps", "gfxengine", "web", "agents", "bust")
SHARE = 0.5      # the top half of the agent: head and chest, like a headshot
HEIGHT = 640     # px (a lineup box is ~840 px tall; a headshot photo is about this)


def bust(path):
    im = Image.open(path).convert("RGBA")
    alpha = im.getchannel("A").point(lambda a: 255 if a > 24 else 0)
    l, t, r, b = alpha.getbbox()
    cut = t + round((b - t) * SHARE)
    top = im.crop((0, t, im.width, cut))
    box = top.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
    top = top.crop((box[0], 0, box[2], top.height))
    if top.height > HEIGHT:
        top = top.resize((round(top.width * HEIGHT / top.height), HEIGHT), Image.LANCZOS)
    return top


def main():
    os.makedirs(OUT, exist_ok=True)
    for agent in sorted(os.listdir(SRC)):
        src = os.path.join(SRC, agent, agent + ".png")
        if os.path.isfile(src):
            bust(src).save(os.path.join(OUT, agent + ".png"), optimize=True)
            print(agent)


if __name__ == "__main__":
    main()
