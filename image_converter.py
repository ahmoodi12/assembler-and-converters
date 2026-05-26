from pathlib import Path
from PIL import Image
from PIL.Image import Resampling
import argparse
from utils_copy import make_file  

def image_to_rgb565(img_path: Path, w, h) -> dict[int, int]:
    img = Image.open(img_path)
    
    # Force RGB mode no matter what
    if img.mode != "RGB":
        img = img.convert("RGB")
    
    # Safe resize
    img = img.resize((w, h), Resampling.LANCZOS)
    
    mem_map = {}
    addr = 0
    
    for y in range(h):
        for x in range(w):
            pixel = img.getpixel((x, y))
            
            # Defensive: if we somehow get a non-tuple pixel (float/int), fix it
            if not isinstance(pixel, tuple) or len(pixel) < 3:
                r = g = b = int(pixel) if isinstance(pixel, (int, float)) else 0
            else:
                r, g, b = pixel[:3]
            
            rgb565 = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            mem_map[addr] = rgb565
            addr += 1
    
    return mem_map


def main():
    parser = argparse.ArgumentParser(description="Convert an image to 64x32 RGB565 and export.")
    parser.add_argument("input", type=Path, help="Input image path")
    parser.add_argument("width", type=int, help="width (default 64)")
    parser.add_argument("height", type=int, help="height (default 32)")
    parser.add_argument("-o", "--output", type=Path, help="Output file path (.bin/.hex/.lgsm)")
    parser.add_argument("-f", "--format", type=str, default="bin", help= "what format the output file should have")
    parser.add_argument("-e", "--endian", default="big", choices=["big", "little"], help="Byte order")
    parser.add_argument("-p", "--pad", type=int, default=None, help="Padding value (default 0)")
    parser.add_argument("-d", "--datawidth", type=int, default=16, help="Data width in bits (default 16)")

    args = parser.parse_args() 

    # Resolve all paths to absolute
    input_path: Path = args.input.resolve()
    output_path = args.output.resolve() if args.output else input_path.with_suffix("." + args.format)
    
    if not input_path.is_file():
        print(f"Program file not found: {args.input}")
        exit()
    
    width = args.width
    height = args.height

    mem_map = image_to_rgb565(input_path, width, height)
    
    size = height * width
    make_file(output_path, mem_map, size, args.endian, args.pad, args.datawidth)

if __name__ == "__main__":
    main()
