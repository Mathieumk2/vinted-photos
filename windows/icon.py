from PIL import Image, ImageDraw


def draw(size=256):
    k = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = lambda *v: tuple(round(x * k) for x in v)
    d.rounded_rectangle(box(2, 12, 62, 56), 10 * k, fill="#0a7d74")
    d.rectangle(box(22, 6, 42, 14), fill="#0a7d74")
    d.ellipse(box(18, 20, 46, 48), fill="white")
    d.ellipse(box(25, 27, 39, 41), fill="#0a7d74")
    return img


if __name__ == "__main__":
    import sys
    draw().save(sys.argv[1], sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
