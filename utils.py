import argparse
import copy
import itertools
import json
import math
from pathlib import Path
import string
import sys
from typing import NoReturn, Optional
from termcolor import colored
from dataclasses import dataclass, field
import re


digit = re.compile(r"([+-]?(?:0x[0-9a-fA-F]+|0b[01]+|0o[0-7]+|\d+))")
label = re.compile(r"\w+")
#operand = re.compile(fr"r\d+|{digit.pattern}|\${digit.pattern}|\w+")
Mnemonic = re.compile(r"\s*(\w+)(.*)")
txt_file = re.compile(r"\w+\.txt")

mask_num = lambda num, bits: ((num + (1 << bits)) if num < 0 else num) & ((1 << bits) - 1)

def addr_range(vals):
    if len(vals) != 2:
        raise argparse.ArgumentTypeError("Need start and end addresses")
    
    try:
        vals = (int(vals[0], 0), int(vals[1], 0))
    except:
        raise ValueError(f"the addresses {vals[0]} and {vals[1]} can't be converted to integer.")
    
    assert vals[0] < vals[1], f"the start address ({vals[0]}) has to be less than the end address ({vals[1]})."
    return vals

def smart_split(s: str):
    s = s.replace(" ", "")
    parts = []
    current = []
    depth = 0
    in_quote = None

    for ch in s:
        if ch in "\"'":
            # toggle quote state
            if in_quote == ch:
                in_quote = None
            elif not in_quote:
                in_quote = ch
        elif not in_quote:
            if ch in "[{(":
                depth += 1
            elif ch in "]})":
                depth -= 1
            elif ch == ',' and depth == 0:
                parts.append(''.join(current))
                current = []
                continue

        current.append(ch)

    # final validation
    assert depth == 0 and not in_quote, "unclosed brackets or quotes"

    if current:
        parts.append(''.join(current))
    return parts

from pathlib import Path

def resolve_import_path(current_file: Path, import_str, project_root: Path) -> Path:
    import_path = Path(import_str.replace("\\", "/"))  # normalize slashes
    full_path = import_path
    # Project-root relative if starts with /
    if import_str.startswith("\\") or import_str.startswith("/"):
        full_path = project_root / str(import_path)[1:]
    # Otherwise, relative to the current file
    else:
        full_path = current_file.parent / import_path
    # Absolute path (Windows / Unix)

    return full_path.resolve()

def find_largest(lst):
    "find largest number in the list"
    biggest = float("-inf")
    if not len(lst):
        return None
    for i, item in enumerate(lst):
        if isinstance(item, int) and item > biggest:
            biggest = item
    return [i, biggest] # type: ignore

def get_current_scope(all_labels: list[dict], indent_level):
    scope_labels = {}
    for labels in all_labels[:min(len(all_labels), max(0, indent_level) + 1)]:
        scope_labels |= labels
    return scope_labels

def expand_dict(org_dict: dict, sub_dicts: list[dict]) -> dict:
    for dict in sub_dicts:
        org_dict |= dict
    return org_dict

def from_base_to_int(num: str, base: str) -> int:
    return int(num, {"bin": 2, "hex": 16, "dec": 10, "oct": 8}[base])

def from_base_to_bin(num: str, base: str) -> str:
    # breaks if the num has a prefix, 0b, 0x, etc
    intval = int(num, {"bin":2, "hex":16, "dec":10, "oct":8}[base])
    bits = { "bin": len(num), "hex": 4 * len(num), "oct": 3 * len(num), "dec": max(intval.bit_length(), 1)}[base]
    return format(intval, f'0{bits}b')

def convert_to_base(n: int, base_name: str) -> str:
    if base_name == "bin":
        return bin(n)[2:]
    elif base_name == "hex":
        return hex(n)[2:]
    elif base_name == "dec":
        return str(n)
    return ""
    
def merge_labels(labels1: list[dict], labels2: list[dict]):
    return [global_scope | local_scope for global_scope, local_scope in itertools.zip_longest(labels1, labels2, fillvalue={})]

def get_indent_count(line: str) -> int:
    m = re.match(r"( *)", line)  # capture all leading spaces
    return len(m.group(1)) # pyright: ignore[reportOptionalMemberAccess]

def find_str_in_list(lst:list[str], string):
    for i, item in enumerate(lst):
        if isinstance(item, str) and item.find(string) > -1:
            return i

def get_mnemonic(line):
    return m.group(1).lower() if (m := Mnemonic.match(line)) else None

def separate_inst(line: str):
    return (m.group(1).lower(), m.group(2)) if (m := Mnemonic.match(line)) else (None, None)

def split_num(mem_map: dict, data_width: int, org_width: int | None, big_endian: bool):
    new_map = {}
    max_val = 1 << data_width
    if org_width is None:
        for address, num in sorted(mem_map.items()):
            parts = []
            while num > 0:
                parts.append(num % max_val)
                num //= max_val
            if not parts:
                parts = [0]

            seq = parts[::-1] if big_endian else parts
            for i, part in enumerate(seq):
                new_map[address + i] = part

    else:
        mask = (1 << data_width) - 1
        width_per_element = math.ceil(org_width / data_width)

        for address, num in sorted(mem_map.items()):
            for i in range(width_per_element):
                if big_endian:
                    shift = org_width - (i + 1) * data_width
                else:
                    shift = i * data_width

                if shift < 0:
                    part = 0
                else:
                    part = (num >> shift) & mask

                new_map[address + i] = part

    return new_map

def print_addr_data_table(data_dict):
    # Sort by address
    for addr, data in sorted(data_dict.items()):
        print(f"{addr:04X}: {data:04X}")
    for addr, data in sorted(data_dict.items()):
        print(f"{data:04X}")

def decode_str_into_unicode(line: str) -> str:
    def replacer(match):
        s = match.group(2)
        if s == "":
            return "0"
        try:
            # Decode escape sequences like \n, \t, \uXXXX, etc.
            decoded = bytes(s, "utf-8").decode("unicode_escape")
        except Exception:
            # If decoding fails, fall back to the raw string
            decoded = s

        # Convert each character to its Unicode code point
        nums = ", ".join(str(ord(c)) for c in decoded)
        return nums

    # Regex matches 'string' or "string", handling escaped quotes
    pattern = r'(["\'])(.*?)(?<!\\)\1'

    return re.sub(pattern, replacer, line)

def remove_comment(line, original_line):
    multi = re.search(r"/\*", line)
    single = re.search(r"(//|#|;)", line)

    if multi is not None:
        line = line[:multi.start()]
        return original_line, line

    if single is not None:
        line = line[:single.start()]
    return None, line

def spread_dict_values(Dict: dict[int, int]): 
    """spread the values in a dict across multiple dicts where each dict has one order of bytes from the values."""
    # breaks when dict is empty
    files_bytes = [{} for n in range(math.ceil(max(Dict.values()).bit_length()/8))]
    for addr, num in Dict.items():
        for i, byte in enumerate(num.to_bytes((math.ceil(num.bit_length()/8)), "little")):
            files_bytes[i][addr] = byte 
    return files_bytes

def dict_value_into_bytes(data: dict[int, int], data_byte_size: int = 0, endian: str = "big") -> dict[int, int]:
    result = {}
    if data_byte_size:
        for addr, num in data.items():
            for byte_i in range(data_byte_size):
                result[addr + byte_i] = (num >> (byte_i*8) if endian == "little" else num >> ((data_byte_size-byte_i-1)*8)) & 0xff
    else:
        for addr, num in data.items():
            byte_array = num.to_bytes((num.bit_length() + 7) // 8 or 1, endian) # type: ignore
            for i, byte in enumerate(byte_array):
                result[addr + i] = byte
    return result


def make_file(filename: Path, mem_map: dict[int, int], size: int, big_endian, pad_num: int | None, data_size, org_width):
    mem_map = split_num(mem_map, (data_size if filename.suffix != ".bin" else 8), org_width, big_endian)
    if filename.suffix == ".bin":
        make_bin_file(filename, mem_map, size, pad_num)
    elif filename.suffix == ".hex":
        make_hex_file(filename, mem_map)
    elif filename.suffix == ".lgsm":
        make_logisim_file(filename, mem_map, size, pad_num)
    else:
        print(f"the output file's '{filename}' suffix is not supported.")

    print(f"created {colored(filename.name, (0xF4, 0xB2, 0x66), attrs=["underline"])}")

def make_hex_file(filename: Path, memory_map):  # pad_value unused here but kept for compatibility
    data_bytes = []
    data_addresses = []

    # Collect bytes and their actual addresses (no gap filling)
    for addr in sorted(memory_map):
        data_bytes.append(memory_map[addr])
        data_addresses.append(addr)

    def encode_hex_record(address, values):
        checksum = (-sum([len(values), (address >> 8) & 0xFF, address & 0xFF, 0x00] + values)) & 0xFF
        return f":{len(values):02X}{address:04X}00{''.join(f'{b:02X}' for b in values)}{checksum:02X}"

    filename = filename.with_suffix(".hex")
    with open(filename, "w") as hex_file:
        i = 0
        while i < len(data_bytes):
            chunk = [data_bytes[i]]
            start_addr = data_addresses[i]
            j = i + 1
            while j < len(data_bytes) and data_addresses[j] == data_addresses[j - 1] + 1 and len(chunk) < 16:
                chunk.append(data_bytes[j])
                j += 1
            hex_file.write(encode_hex_record(start_addr, chunk) + "\n")
            i = j

        # End-of-file record
        hex_file.write(":00000001FF\n")

    
def make_bin_file(filename: Path, memory_map: dict, size: int, pad_num: int | None = 0):
    prev_addr = -1  
    bytes_out = []
    filename = Path(filename)
    
    for addr in sorted(memory_map):
        # Fill all addresses up to current one
        gap = addr - prev_addr - 1
        if gap > 0 and pad_num is not None:
            bytes_out.extend([pad_num] * gap)

        bytes_out.append(memory_map[addr])
        prev_addr = addr

    # Pad to full memory size
    if len(bytes_out) < size and pad_num is not None:
        bytes_out.extend([pad_num] * (size - len(bytes_out)))

    filename = filename.with_suffix(".bin")
    with open(filename, "wb") as bin_file:
        bin_file.write(bytearray(bytes_out))

def make_logisim_file(filename: Path, mem_map: dict[int, int], size: int, pad_num: int | None = None):
    output, prev = [], -1
    pad_edges = (pad_num is not None)
    if not pad_edges:
        pad_num = 0
    
    for addr in sorted(mem_map.keys()):
        gap = addr - prev - 1

        if prev != -1 and not pad_edges:
            if gap > 1: 
                output.append(f"{gap}*{pad_num:X}")
            elif gap == 1:
                output.append(f"{pad_num:X}")

        output.append(f"{mem_map[addr]:X}")
        prev = addr

    # padding to size if pad edges
    gap = size - prev - 1
    if pad_edges:
        if gap > 1: 
            output.append(f"{gap}*{pad_num:X}")
        elif gap == 1:
            output.append(f"{pad_num:X}")

    filename.write_text("\n".join(output))


