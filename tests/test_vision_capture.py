from PIL import Image, ImageDraw

from cmstudio_mcp.vision_capture import crop_black_borders


def test_crop_black_borders_removes_only_outer_black_area() -> None:
    image = Image.new("RGB", (100, 80), "black")
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 15, 60, 45), fill="white")

    cropped, bbox = crop_black_borders(image)

    assert bbox == [10, 15, 61, 46]
    assert cropped.size == (51, 31)
    assert cropped.getpixel((0, 0)) == (255, 255, 255)
    assert cropped.getpixel((50, 30)) == (255, 255, 255)


def test_crop_black_borders_keeps_image_without_black_border() -> None:
    image = Image.new("RGB", (20, 10), "red")
    ImageDraw.Draw(image).point((19, 9), fill="blue")

    cropped, bbox = crop_black_borders(image)

    assert bbox is None
    assert cropped.size == image.size
    assert cropped.getpixel((0, 0)) == (255, 0, 0)
    assert cropped.getpixel((19, 9)) == (0, 0, 255)


def test_crop_black_borders_keeps_all_black_image_instead_of_empty_crop() -> None:
    image = Image.new("RGB", (12, 7), "black")

    cropped, bbox = crop_black_borders(image)

    assert bbox is None
    assert cropped.size == (12, 7)
    assert cropped.getbbox() is None
