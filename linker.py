import argparse
import json
import math
from pathlib import Path
import time
from termcolor import colored
import utils_copy as u_c


if __name__ == "__main__":
    argparser = argparse.ArgumentParser(description="Assemble a program using a custom ISA.")
    argparser.add_argument("link_file", type=Path, help="Path to the linking file")
    argparser.add_argument("-o", "--output", type=Path, help="Path for the output binary file")
    argparser.add_argument("-m", "--multi", action="store_true", help="Enable multi-file output (only needed for multi-byte ISA instructions)")
    argparser.add_argument("-f", "--format", type=str, default="bin", help= "what format the output file should have")
    argparser.add_argument("-e", "--endian", type=str, default="big", help= "if the file is in binary or logisim format then this is needed.")
    argparser.add_argument("-d", "--data_width", type=int, default=8, help= "the data width of the rom")
    argparser.add_argument("-P", "--pad", type = int, default=None, help="whether the resulting file should be padded and if so what num")


    args = argparser.parse_args()

    project_root = Path(__file__).resolve().parent.parent

    # Resolve all paths to absolute
    input_path: Path = args.link_file
    output_path = args.output.with_suffix("." + args.format) if args.output else input_path.with_suffix("." + args.format)
    pad = args.pad

    if not input_path.is_file():
        print(f"Program file not found: {args.link_file}")
        exit()

    start = time.time()

    with open(input_path, "r", encoding="utf-8") as f: # type: ignore
        linker: dict = json.load(f)

    data_width = linker["data width"]
    mem_map = {}
    bytes_per_address = math.ceil(data_width/8)

    for filename, address_range in linker["files"].items():
        filepath = u_c.resolve_import_path(input_path, filename, project_root)

        if not filepath.is_file():
            print(f"the file '{filepath.name}' doesn't exist.")
            exit(1)

        for i, addr in enumerate(address_range):
            if isinstance(addr, str):
                address_range[i] = int(addr, 0)

        if filepath.suffix == ".lgsm":
            with open(filepath.resolve(), "r") as file:
                file_contents = file.readlines()

            file_mem_map = {}
            offset = address_range[0]
            for addr, num in enumerate(file_contents[:]):
                parts = num.split("*")
                if len(parts) == 2:
                    num = int(parts[1], 16)
                    iterations = int(parts[0])
                    offset += iterations
                else:
                    file_mem_map[addr + offset] = int(num, 16)

            if len(address_range) == 2 and len(file_mem_map) > address_range[1] + 1 - address_range[0]:
                print(f"the file '{filename}' is bigger than {address_range[1] + 1 - address_range[0]} addresses.")
                exit()

        elif filepath.suffix == ".bin":
            with open(filepath.absolute(), "rb") as file:
                file_contents = file.read()

            file_contents = list(file_contents)
            file_mem_map = {}

            if len(address_range) == 2 and len(file_contents)//bytes_per_address != address_range[1] + 1 - address_range[0]:
                print(f"the file '{filename}' isn't {address_range[1] + 1 - address_range[0]} addresses big.")
                exit()
            
            addr = address_range[0]
            num = 0
            byte_i = 0
            for byte in file_contents:
                if byte_i == bytes_per_address:
                    file_mem_map[addr] = num
                    addr += 1
                    byte_i = 0
                    num = 0
                else:
                    byte_i += 1
                num = (num<<8) + byte
            
        else:
            print(f"unknown filetype '{filepath.absolute()}'")
            exit()
        
        if addr := next((addr for addr in file_mem_map if addr in mem_map), None):
            print(f"the address '{addr}' is shared between two files.")
            exit()
        
        mem_map |= file_mem_map
                        
    u_c.make_file(output_path, mem_map, linker["size"], args.endian, data_size=data_width, pad_num=pad)    
    print(f"{colored("completed", (0, 0xff, 0))} in {(time.time() - start):.4f}s")


