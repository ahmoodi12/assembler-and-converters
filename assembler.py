import ast
from dataclasses import dataclass, field
import json
import re
import time
from termcolor import colored
from utils import *
from pathlib import Path
import argparse 
import operator
from data import *

def main():
    parser = argparse.ArgumentParser(description="Assemble a program using a custom ISA.")
    parser.add_argument("program", type=Path, help="Path to the input program file")
    parser.add_argument("isa", type=Path, help="Path to the ISA definition file")
    parser.add_argument("-o", "--output", type=Path, help="Path for the output binary file")
    parser.add_argument("-s", "--size", default=None, type=int, help="the address width of the mem module")
    parser.add_argument("-d", "--debug", action="store_true", help="make a file with debug info")
    parser.add_argument("-f", "--format", type=str, default="bin", help= "what format the output file should have")
    parser.add_argument("-e", "--endian", type=str, default="big", help= "if the file is in binary then this is needed.")
    parser.add_argument("-p", "--part", nargs=2, metavar=("START", "END"), type=str, help="Specify start and end address")
    parser.add_argument("-P", "--pad", type = int, default=None, help="whether the resulting file should be padded and if so what num")
    parser.add_argument("-w", "--warn", action="store_true", default=False, help=" give any warnings if any occour.")

    args = parser.parse_args()

    # Resolve all paths to absolute
    program_path: Path = args.program.resolve()
    isa_path = args.isa.resolve()
    output_path = args.output.resolve() if args.output else program_path.with_suffix("." + args.format)
    
    if not program_path.is_file():
        print(f"Program file not found: {args.program}")
        exit()
    if not isa_path.is_file():
        print(f"ISA file not found: {args.isa}")
        exit()

    settings = {}
    if args.size:
        settings["size"] = args.size
    if args.endian != "big":
        settings["endian"] = args.endian
    if args.warn:
        settings["warn"] = True
    if args.debug:
        settings["debug"] = True   

    part = addr_range(args.part) if args.part else None
    if part is None:
        settings["pad num"] = args.pad
    else:
        settings["pad num"] = args.pad if args.pad is not None else 0
        settings["section"] = part

    start = time.time()
    Assembler().run(program_path, isa_path, output_path, settings)
    print(f"{colored("completed", (0, 0xff, 0))} in {(time.time() - start):.4f}s\n")
    pass

project_root = Path(__file__).resolve().parent.parent



required_isa_keys = ["op types", "hardware", "encoding", "syntax"]
required_hw_keys = [
        "reg file", "address width",
        "data width", "opcode size"
    ]

visited_files = []

class SafeEvaluator:
    # Allowed operators
    operators = {
        # Arithmetic
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,

        # Bitwise
        ast.BitOr: operator.or_,
        ast.BitAnd: operator.and_,
        ast.BitXor: operator.xor,
        ast.LShift: operator.lshift,
        ast.RShift: operator.rshift,
        ast.Invert: operator.invert,

        # Unary
        ast.USub: operator.neg,
        ast.UAdd: operator.pos,
        ast.Not: operator.not_,

        # Boolean logic
        ast.And: lambda a, b: a and b,
        ast.Or:  lambda a, b: a or b,

        # Comparisons
        ast.Eq: operator.eq,
        ast.NotEq: operator.ne,
        ast.Lt: operator.lt,
        ast.LtE: operator.le,
        ast.Gt: operator.gt,
        ast.GtE: operator.ge,
    }

    def eval_expr(self, expr):
        try:
            node = ast.parse(expr, mode='eval').body
            return self._eval(node)
        except Exception:
            return expr  # keep as-is if invalid

    def _eval(self, node):
        if isinstance(node, ast.Constant):
            return node.value

        elif isinstance(node, ast.BinOp):
            return self.operators[type(node.op)](
                self._eval(node.left),
                self._eval(node.right)
            )

        elif isinstance(node, ast.UnaryOp):
            return self.operators[type(node.op)](self._eval(node.operand))

        elif isinstance(node, ast.BoolOp):
            result = self._eval(node.values[0])
            for v in node.values[1:]:
                result = self.operators[type(node.op)](result, self._eval(v))
            return result

        elif isinstance(node, ast.Compare):
            left = self._eval(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = self._eval(comparator)
                if not self.operators[type(op)](left, right):
                    return False
                left = right
            return True

        else:
            raise ValueError(f"Unsafe or unsupported expression: {type(node).__name__}")


# Example
safe_eval = SafeEvaluator()

@dataclass
class Block:
    name: str
    line_i: int   # start
    scope: int = 0
    parent: "Block | None" = None
    children: list["Block"] = field(default_factory=list)
    labels: dict[str, int | str] = field(default_factory=dict)
    variables: dict[str, str] = field(default_factory=dict)
    first_lines: dict[int, str] = field(default_factory=dict)
    pseudo_expanded: dict[int, list[str]] = field(default_factory=dict)
    addressed_lines: dict[tuple, list] = field(default_factory=dict)
    scope_labels: dict[str, int | str] = field(default_factory=dict)
    scope_vars: dict[str, str] = field(default_factory=dict)
    scope_definitions: dict[str, str|int] = field(default_factory=dict)
    includes_to_process: list["Assembler"] = field(default_factory=list)

    def find_child(self, line_i):
        return next((child for child in self.children if child.line_i == line_i), None)

    def update_scope_labels(self):
        curr_parent = self.parent
        self.scope_labels = self.labels.copy()
        while curr_parent is not None:
            self.scope_labels = curr_parent.labels | self.scope_labels
            curr_parent = curr_parent.parent
        return self.scope_labels

    def update_scope_vars(self):
        curr_parent = self.parent
        self.scope_vars = self.variables.copy()
        while curr_parent is not None:
            self.scope_vars = curr_parent.variables | self.scope_vars
            curr_parent = curr_parent.parent
        return self.scope_vars
    
    def update_family_tree_labels(self):
        self.update_scope_labels()
        for child in self.children:
            child.update_family_tree_labels()

    def update_family_tree_vars(self):
        self.update_scope_vars()
        for child in self.children:
            child.update_family_tree_vars()

    def get_all_definitions(self):
        # local labels override local vars.
        curr_parent = self.parent
        self.scope_definitions = self.variables | self.labels
        while curr_parent is not None:
            self.scope_definitions = (curr_parent.variables | curr_parent.labels) | self.scope_definitions 
            curr_parent = curr_parent.parent
        return self.scope_definitions

class Assembler:
    def __init__(self, main_block: Block | None = None, global_vars: dict | None = None, address: int | None = None, virt_addr: int | None = None, parent_file: Path | None = None, global_labels: dict | None = None):
        self.main_block = main_block or Block("", 0, 0, None, labels={})
        self.global_labels = global_labels or {}
        self.global_vars = global_vars or {}
        self.address = address
        self.parent_file = parent_file
        self.vals = {}
        self.val_origins = {}
        self.dubug_lines = []
        self.mem_map = {}
        self.included_vals = {}
        self.stage = 0
        self.virt_addr = virt_addr

    def run(self, program_file: Path, isa_file: Path, output_file: Path, settings: dict):
        visited_files.clear()
        visited_files.append(program_file.resolve())
        
        self.show_warnings = bool("warn" in settings)
        self.settings = settings    
    
        self.isa_file = isa_file
        with open(isa_file, "r", encoding="utf-8") as f: 
            raw_isa: dict = json.load(f)

        self.current_file: Path = isa_file
        self.isa, self.hardware = self.load_isa(raw_isa)

        dir_op_types["address"]["size"] = self.hardware["address width"]
        dir_op_types["value"]["size"] = self.hardware["data width"]
        DEFAULT_OP_TYPES["address"]["size"] = self.hardware["address width"]
        DEFAULT_OP_TYPES["value"]["size"] = self.hardware["data width"]
        DEFAULT_OP_TYPES["relative address"]["size"] = self.hardware["data width"]

        self.current_file = program_file
        with open(program_file, "r", encoding="utf-8") as f: 
            self.whole_program: str = f.read()
        
        self.lines = self.whole_program.splitlines()

        self.mem_size = settings.get("size", 2**self.hardware["address width"])
        self.isa["op types"] = DEFAULT_OP_TYPES | self.isa["op types"]
        
        # 1. parse indentation, group blocks of code into objs, remove comments, change any str to int, int, int etc.
        # 2. expand pseudo insts and decode .def, use recursive decoding later when getting var value
        # 3. address every block, label and inst, to address i need know where every block line i and give every block a start address when we reach it, will need to parse .org and .reserv, take note to .num by incrementing the address but don't parse it yet
        # 5. decode other directives, wait for any includes to go through the same pipeline, add them to the current pipeline
        # 4. evaluate mathematical constant evals such as label + var or label >> var etc, replace with result of mathematical operation, check and parse instructions, basically make all inst ops numbers since at this stage that's possible
        # 6. go through every block and assemble instructions into their encoding
        # 7. make a mem map using all insts and vals, insts have a encoding to follow.
        self.stage += 1
        self.make_blocks(self.main_block)
        self.main_block.update_family_tree_labels()

        self.stage += 1
        self.expand_pseudo_insts_decode_def(self.main_block)
        self.main_block.update_family_tree_vars()
        
        self.stage += 1
        address_physical_width = len(hex(2**self.hardware["address width"]-1))-2
        debug_lines = self.address_lines(self.main_block, [((" "*(address_physical_width+2)) + line + "\n") for line in self.lines], "debug" in self.settings, address_physical_width)
        
        self.main_block.update_family_tree_labels()
        self.main_block.update_family_tree_vars()

        # make debug file
        if "debug" in settings:
            with open(program_file.with_suffix(".debug"), "w", encoding="utf-8") as f:
                f.writelines(debug_lines)
            print(f"created {colored(program_file.with_suffix(".debug").name, (0xF4, 0xB2, 0x66), attrs=["underline"])}")

        self.stage += 1
        self.process_include(self.main_block)
        
        self.stage += 1
        self.eval_expressions(self.main_block)

        self.stage += 1
        self.decode_dirs(self.main_block)
        
        self.stage += 1
        self.assemble_program(self.main_block)

        self.stage += 1

        if addr := next((address for address in self.mem_map.keys() if address in self.vals), None):
            self.error(f"the address {addr} or {hex(addr)} has a collision between the val '{self.vals[addr]}' or in ascii '{chr(self.vals[addr])}' and a instruction, in machine code {hex(self.mem_map[addr])}.", line_content=self.val_origins[addr])
       
        self.mem_map |= self.vals

        print(f"the total program is {colored(f'0x{len(self.mem_map):X}', "green")} or {colored(str(len(self.mem_map)), "green")} addresses big.")

        if "section" in settings:
            start, end = settings["section"]
            self.mem_map = self.mem_map[start:end]

        make_file(output_file, self.mem_map, self.mem_size, "endian" not in settings, settings.get("pad num"), self.hardware["data width"], None)


    def process_import(self, program_file: Path, isa: dict, hardware: dict, settings, address_physical_width):
        """expects main block labels and vars, global labels and vars to be initialized we check later if it interferes with the parent"""
        visited_files.append(program_file.resolve())
        self.settings = settings
        self.show_warnings = bool("warn" in self.settings)
        self.isa, self.hardware = isa, hardware

        self.current_file = program_file
        with open(program_file, "r", encoding="utf-8") as f: # type: ignore
            self.whole_program: str = f.read()
        
        self.lines = self.whole_program.splitlines()

        self.mem_size = self.settings.get("size", 2**self.hardware["address width"])

        self.stage += 1
        self.make_blocks(self.main_block)
        self.main_block.update_family_tree_labels()

        self.stage += 1
        self.expand_pseudo_insts_decode_def(self.main_block)
        self.main_block.update_family_tree_vars()
        
        self.stage += 1
        debug_lines = self.address_lines(self.main_block, [(" "*(address_physical_width+2)) + line + "\n" for line in self.lines], "debug" in self.settings, address_physical_width)
        
        # make debug file
        if "debug" in self.settings:
            with open(program_file.with_suffix(".debug"), "w", encoding="utf-8") as f:
                f.writelines(debug_lines)
            print(f"created {colored(program_file.with_suffix(".debug").name, (0xF4, 0xB2, 0x66), attrs=["underline"])}")

        return self.main_block
    
    def process_include(self, main_block: Block):
        # now that all labels and vars are resolved i can process includes
        for include in main_block.includes_to_process:
            # local
            include.main_block.labels = main_block.labels           
            include.main_block.variables = main_block.variables

            # global
            include.global_vars = self.global_vars
            include.global_labels = self.global_labels            

            include.stage += 1
            include.process_include(include.main_block)
            
            include.main_block.update_family_tree_labels()
            include.main_block.update_family_tree_vars()
            
            include.stage += 1
            include.eval_expressions(include.main_block)

            include.stage += 1
            include.decode_dirs(include.main_block)
            
            include.stage += 1
            include.assemble_program(include.main_block)

            for addr in include.mem_map.keys():
                if addr in self.mem_map:
                    self.error(f"the included file '{include.current_file.name}' and the another file have a confliction at address {hex(addr)}. include is from '{self.current_file.name}'", )
            self.mem_map |= include.mem_map

            # vals
            if val := next(((addr, val) for addr, val in self.vals.items() if addr in include.vals), None):
                self.error(f"the included num '{val[1]}' and the other included num '{include.vals[val[0]]}' share the address of {val[0]}.", line_content=f"{include.val_origins[val[0]]}\n{self.val_origins[val[0]]}")
            self.vals |= include.vals
            self.val_origins |= include.val_origins

        for child in main_block.children:
            self.process_include(child)

    # pipeline:
    def make_blocks(self, main_block: Block):
        multi_line_comment = None
        next_higher_indent = False
        prev_indent = 0
        current_block = main_block 
        lines = self.lines.copy()
        indents = [0]
        comment_i = None
        prev_label = ""
        for line_i, line in enumerate(lines):
            org_line = line

            # convert all strs expect filenames
            if all(
                not line.strip().lower().startswith(dir_name)
                for dir_name, syntax in DIR_SYNTAX.items()
                if "file" in syntax):                
                line = decode_str_into_unicode(line) # pyright: ignore[reportArgumentType]

            # comment removing
            if multi_line_comment is not None:
                if not (m := re.search(r"\*/", line)):
                    comment_i = None
                    continue
                line = line[m.end():]

            multi_line_comment, line = remove_comment(line, org_line)
            if isinstance(multi_line_comment, str):
                comment_i = line_i

            if not line.strip(): 
                continue 
            
            # indents and labels
            current_indent = get_indent_count(line)
            
            if not next_higher_indent:
                if current_indent > prev_indent: 
                    self.error("indent increased unexpectedly.", line_i, org_line, org_line, True, fatal_error=False) # type: ignore
                
                elif current_indent not in indents:
                    self.error("indent amount does not match any other indent amount.", line_i, org_line, org_line) # type: ignore
            elif current_indent <= prev_indent:
                self.error("expected indentation after label", line_i, f"{prev_label}\n{self.lines[line_i]}", is_warning=True)

            next_higher_indent = False

            if current_indent > indents[-1]:
                indents.append(current_indent)
            current_indent_level = indents.index(current_indent)

            while current_block.parent is not None and current_indent_level < current_block.scope:
                current_block = current_block.parent

            prev_indent = current_indent

            # groups: 1 = either type, 2 = global, 3 = local, 4 = any extra gibbrish
            label:re.Match = re.match(r"\s*((__\w+__)|(\w+)):(.*)", line) # type: ignore
            
            if label is not None:
                prev_label = org_line
                next_higher_indent = True     

                # line is inside the labels scope
                line = line.strip().replace(label.group(1) + ":", label.group(4).strip()) 

                if label.group(1) in self.isa["syntax"]:
                    self.error(f"the label is overwritting a instruction name.", line_i, org_line, label.group(1), fatal_error=False) 

                if label.group(1) in current_block.scope_labels:
                    self.error(f"the labels '{label.group(1)}' match eachother.", line_i, org_line, label.group(1), fatal_error=False) # pyright: ignore[reportCallIssue]

                if label.group(2) is not None:
                    if label.group(2) in self.global_labels:
                        self.error(f"the global labels '{label.group(2)}' match eachother.", line_i, org_line, label.group(2), fatal_error=False) # pyright: ignore[reportCallIssue]
                    
                    self.global_labels[label.group(2)] = str(line_i)

                else:
                    current_block.labels[label.group(3)] = str(line_i)

                # add label to pseudo_expanded. for the address resolution later
                current_block.pseudo_expanded[line_i] = []

                current_block.children.append(Block(label.group(1), line_i, current_indent_level + 1, current_block)) 
            
                current_block = current_block.children[-1]

            # stores line if line isn't empty, if line has label then we store what's after the label
            if line.strip():   
                current_block.first_lines[line_i] = line.strip()
                
        if multi_line_comment:
            self.error("unclosed multiline comment. anything after it will be ignored", comment_i, multi_line_comment, "/*", is_warning=True)

    def expand_pseudo_insts_decode_def(self, main_block: Block):   # also checks for invalid dirs
        def expand(mnemonic, ops, org_mnemonic) -> list[str]:
            syntax = self.isa["syntax"][mnemonic]
            if isinstance(syntax, str):
                syntax = self.isa["syntax temp"][syntax]

            ops = smart_split(ops)

            if len(syntax) != len(ops):
                self.error(f"the instruction '{mnemonic}'{f'from the pseudo instruction \'{org_mnemonic}\'' if org_mnemonic != mnemonic else ""} expects {len(syntax)} operand(s), but got {len(ops)}.", line_i=line_i, line_content=self.lines[line_i], highlight=mnemonic)

            expanded_lines: list[str] = []
            for expanded_line in self.isa["pseudo"][mnemonic]:
                for i, op in enumerate(ops):
                    expanded_line = expanded_line.replace("{" + f"op{i+1}" + "}", op)
                line_mnemonic, op_part = separate_inst(expanded_line)
                if line_mnemonic is None:
                    self.error(f"the instruction '{mnemonic}'{f'from the pseudo instruction \'{org_mnemonic}\'' if org_mnemonic != mnemonic else ""} has is invalid.", line_i=line_i, line_content=self.lines[line_i], highlight=mnemonic, )
                if line_mnemonic in self.isa["pseudo"]:  # recursive expansion
                    expanded_lines.extend(expand(line_mnemonic, op_part, mnemonic)) 
                else:
                    expanded_lines.append(expanded_line)
            return expanded_lines

        for line_i, line in main_block.first_lines.items():
            if (dir := re.match(r'(\.\w+)(.*)', line)):
                if dir.group(1) not in DIR_SYNTAX:
                    self.error("unknown directive.", line_i, self.lines[line_i], dir.group(1))

                if dir.group(1) == ".def":
                    ops = smart_split(dir.group(2))

                    if len(ops) != 2:
                        self.error(f"expected 2 operands but got {len(ops)}, perhaps you're missing commas.", line_i, self.lines[line_i], dir.group(1))
        
                    if ops[0] in self.isa["syntax"]:
                        self.error(f"{dir.group(0)} is redefining {self.isa["syntax"][ops[0]]}", line_i=line_i, line_content=self.lines[line_i], highlight=ops[0])
                    if not re.match(dir_op_types["variable"]["re"], ops[0]):
                        self.error("variable name can only have letters, underscores and numbers.", line_i, self.lines[line_i], ops[0])
                    if ops[0] in self.global_vars and self.global_vars[ops[0]] != ops[1]:
                        self.error(f"the variable '{ops[0]}' is overwritting another var.", line_i, self.lines[line_i], ops[0], fatal_error=False)
                    if ops[0] in main_block.update_scope_vars() and main_block.scope_vars[ops[0]] != ops[1]:
                        self.error(f"the variable '{ops[0]}' is overwritting another var.", line_i, self.lines[line_i], ops[0], fatal_error=False)
                    if ops[0] in self.global_labels or ops[0] in main_block.scope_labels:
                        self.error(f"the variable '{ops[0]}' is overwritting a label", line_i, self.lines[line_i], ops[0], fatal_error=False)
                    if ops[0].startswith("__") and ops[0].endswith("__"):
                        self.global_vars[ops[0]] = ops[1]
                    else:
                        main_block.variables[ops[0]] = ops[1]
                else:
                    main_block.pseudo_expanded[line_i] = [line]

            elif (seperated := separate_inst(line)) and seperated[0] in self.isa["pseudo"]:
                main_block.pseudo_expanded[line_i] = expand(seperated[0], seperated[1], seperated[0])
            else:
                main_block.pseudo_expanded[line_i] = [line]
        
        for block in main_block.children:
            self.expand_pseudo_insts_decode_def(block)

    def address_lines(self, main_block: Block, debug_lines, debug, address_physical_width):       
        for line_i, lines in sorted(main_block.pseudo_expanded.items()):
            if debug:
                debug_lines[line_i] = f"{" "*(address_physical_width-4) + "NULL" if self.address is None else format(self.address, f"0{address_physical_width}x")}: {self.lines[line_i]}\n"
            
            # resolve local labels
            for label, label_i in main_block.labels.items():
                if isinstance(label_i, str) and int(label_i) == line_i:
                    label_i = int(label_i)
                    if self.address is None:
                        self.error("address is not yet defined.", label_i, self.lines[label_i], label)
                    else:
                        main_block.labels[label] = self.address if self.virt_addr is None else self.virt_addr
                        label_block = main_block.find_child(label_i)
                        if label_block is None:
                            self.error("couldn't find child label.")
                        else:
                            self.address_lines(label_block, debug_lines, debug, address_physical_width)
                            break

            # resolve global labels
            for label, label_i in self.global_labels.items():
                if isinstance(label_i, str) and int(label_i) == line_i:
                    label_i = int(label_i)
                    if self.address is None:
                        self.error("address is not yet defined.", label_i, self.lines[label_i], label)
                    else:
                        self.global_labels[label] = self.address if self.virt_addr is None else self.virt_addr
                        label_block = main_block.find_child(label_i)
                        if label_block is None:
                            self.error("couldn't find child label.")
                        else:
                            self.address_lines(label_block, debug_lines, debug, address_physical_width)
                            break

            for line in lines:
                if self.address is not None and self.address >= self.mem_size: 
                    self.error(f"address went out of the addressing space of {self.mem_size}.", line_i, self.lines[line_i])

                # groups: 1 = dir, 2 = params
                if (dir := re.match(r'\s*(\.\w+)(.*)', line)) and dir.group(1) in DIR_SYNTAX:
                    dir_str = dir.group(1)

                    ops = smart_split(dir.group(2))

                    if dir_str == ".num":
                        if not ops:
                            self.error(".num excepts atleast 1 operand, this has 0 and will be skipped", line_i, self.lines[line_i], dir_str, fatal_error=False)
                        elif self.address is None:
                            self.error("address is not yet defined.", line_i, self.lines[line_i], dir_str)
                        else:
                            main_block.addressed_lines[(self.virt_addr, self.address)] = [line_i, line] 
                            if self.virt_addr is not None: self.virt_addr += len(ops)
                            self.address += len(ops)
                        continue
                
                    # only resolve labels and addressing here, finish include seperatatly a little later, just after this for loop
                    if dir_str in (".include", ".import", ".raw"):
                        if not ops: 
                            self.error(f"{dir_str} expects 1 operand.", line_i, self.lines[line_i], dir_str)

                        included_file = resolve_import_path(self.current_file, ops[0].strip().strip('"').strip("'"), project_root)
                        if not included_file.is_file(): self.error(f"{dir_str} file '{included_file.absolute()}' doesn't exist.", line_i, self.lines[line_i], line)

                        if dir_str == ".raw":
                            start = self.address
                            raw_data = self.extract_raw_data(included_file, line_i)
                            if addr := next((addr for addr in self.vals.keys() if addr in raw_data), None):
                                self.error(f"the imported val '{raw_data}' is colliding at addr {addr} or {hex(addr)}", line_i, self.lines[line_i])
                            self.vals |= raw_data
                            if self.virt_addr is not None: self.virt_addr += (self.address - start)    # pyright: ignore[reportOperatorIssue]
                            continue

                        if self.current_file and self.current_file.resolve() == included_file.resolve():
                            self.error(f"{dir_str} tried including/importing itself, ignored.", line_i, self.lines[line_i], is_warning=True)
                            continue
                        if self.parent_file and self.parent_file.resolve() == included_file.resolve():
                            self.error(f"circular {dir_str} between '{self.current_file.name}' and '{included_file.name}'.", line_i, self.lines[line_i], is_warning=True)
                            continue
                        if included_file.resolve() in visited_files:
                            self.error(f"indirect circular {dir_str} between '{self.current_file.name}' and '{included_file.name}'.", line_i, self.lines[line_i], is_warning=True)
                            continue

                        temp_asm = Assembler(Block(included_file.name, line_i, 0, main_block, variables=main_block.variables), self.global_vars, self.address, self.virt_addr, self.current_file)
                        included_block = temp_asm.process_import(included_file, self.isa, self.hardware, self.settings, address_physical_width)

                        self.address = temp_asm.address
                        self.virt_addr = temp_asm.virt_addr

                        # merge the included labels with parent labels
                        if label := next((l for l in self.global_labels if l in temp_asm.global_labels), None):
                            self.error(f"collision! global label '{label}' between '{included_file.name}' and '{self.current_file.name}'.", line_i, self.lines[line_i])
                        self.global_labels |= temp_asm.global_labels

                        main_block.update_scope_labels()
                        if label := next((l for l in main_block.scope_labels if l in included_block.labels), None):
                            self.error(f"collision! local label '{label}' conflicts with global between '{included_file.name}' and '{self.current_file.name}'.", line_i, self.lines[line_i])
                        main_block.labels |= included_block.labels

                        if label := next((l for l in self.global_labels if l in included_block.labels), None):
                            self.error(f"collision! global '{label}' conflicts with local between '{included_file.name}' and '{self.current_file.name}'.", line_i, self.lines[line_i])

                        if dir_str == ".include": 
                            main_block.includes_to_process.append(temp_asm)
                        continue

                    syntax = DIR_SYNTAX[dir_str]
                    
                    main_block.update_scope_labels()
                    main_block.update_scope_vars()
                    for op_i, op in enumerate(ops):
                        op = self.replace_label(op, main_block)
                        op = self.replace_variable(op, main_block, line_i)
                        ops[op_i] = self.eval_expr(op)

                    if len(syntax) != len(ops):
                        self.error(f"expected {len(syntax)} operand(s), but got {len(ops)}, perhaps you're missing commas.", line_i, self.lines[line_i], dir_str)

                    for i, exp_op_type in enumerate(syntax):
                        ops[i] = self.parse_operand(ops[i], exp_op_type, dir_op_types, self.address, line_i, self.lines[line_i])[0]
                    
                    if dir_str == ".virt_sect":
                        self.virt_addr = ops[0]
                    
                    if dir_str == ".virt_end":
                        self.virt_addr = None
                        
                    if dir_str == ".reserv":
                        if self.address is None:
                            self.error("address is not yet defined.", line_i, line, dir_str)
                        
                        #for _ in range(ops[0]):
                        #    self.vals[self.address] = 0
                        self.address += ops[0] # pyright: ignore[reportOperatorIssue]
                        if self.virt_addr is not None: self.virt_addr += ops[0]

                    if dir_str == ".org":
                        start = self.virt_addr
                        if self.virt_addr is not None: 
                            self.virt_addr = ops[0]
                            self.address += self.virt_addr - start
                        else: self.address = ops[0]

                elif (mnemonic := get_mnemonic(line)):
                    if mnemonic not in self.isa["syntax"]:
                        self.error("unknown instruction.", line_i, line, mnemonic)

                    if self.address is None:
                        self.error("address is not yet defined.", line_i, line, mnemonic)
                    else:
                        main_block.addressed_lines[(self.virt_addr, self.address)] = [line_i, line] 
                        steps = len(self.isa.get("encoding temp", {}).get(self.isa["encoding"][mnemonic], self.isa["encoding"][mnemonic]))
                        if self.virt_addr is not None: self.virt_addr += steps
                        self.address += steps
                
        return debug_lines
    
    def extract_raw_data(self, filepath: Path, line_i: int) -> dict:
        data_width = self.settings.get("data size", self.hardware["data width"])
        bytes_per_address = math.ceil(data_width / 8)

        if self.address is None:
            self.error("address not yet defined.", line_i, self.lines[line_i])
            exit(1) # for pylance

        if filepath.suffix == ".bin":
            with open(filepath.absolute(), "rb") as file:
                file_contents = file.read()

            file_contents = list(file_contents)
            file_mem_map = {}

            num = 0
            byte_i = 0
            for byte in file_contents:
                num = (num << 8) + byte
                byte_i += 1
                if byte_i == bytes_per_address:
                    file_mem_map[self.address] = num
                    self.address += 1
                    num = 0
                    byte_i = 0

            # Handle leftover bytes if file size not multiple of bytes_per_address
            if byte_i:
                file_mem_map[self.address] = num
                self.address += 1
        
        elif filepath.suffix == ".lgsm":
            with open(filepath.resolve(), "r") as file:
                file_contents = file.readlines()

            address = self.address
            file_mem_map = {}
            offset = 0
            for line in file_contents:
                parts = line.split("*")
                if len(parts) == 2:
                    num = int(parts[1], 16)
                    iterations = int(parts[0])
                    offset += iterations
                else:
                    file_mem_map[address + offset] = int(line, 16)
                    address += 1
            self.address = address + offset

        else:
            self.error("unknown file type.", line_i, self.lines[line_i])
            exit(1)   # for pylance
        return file_mem_map


    def eval_expressions(self, main_block: Block):
        main_block.get_all_definitions()   # updates scope definitions
        for address, line in sorted(main_block.addressed_lines.items()):
            line_i, line = line
            if not(m := re.fullmatch(r"(\.?\w+)(?: (.+))?", line)):
                self.error("invalid line.", line_i, self.lines[line_i])
        
            mnemonic, op_part = m.groups()  # pyright: ignore[reportOptionalMemberAccess]
            if op_part is None:
                main_block.addressed_lines[address] = [line_i, [mnemonic]]
                continue
            
            ops = smart_split(op_part)

            for op_i, op in enumerate(ops):
                op = self.replace_op_def(op, main_block, line_i)
                ops[op_i] = self.eval_expr(op)

            # line is now a list of ops including mnemonic
            main_block.addressed_lines[address] = [line_i, [mnemonic] + ops]

        for block in main_block.children:
            self.eval_expressions(block)

    def eval_expr(self, op):
        return safe_eval.eval_expr(op)
    
    def decode_dirs(self, main_block: Block):
        for (self.virt_addr, self.address), line in list(main_block.addressed_lines.items()):
            line_i, line = line
            if dir := re.match(r'(\.\w+)', line[0]):
                dir_str = dir.group(1)
                if dir_str == ".num":
                    vals = line[1:]
                    address = self.address
                    for num_str in vals:
                        if isinstance(num_str, str):
                            try:
                                num = int(num_str, 0) 
                            except ValueError:
                                self.error(f"the num '{num_str}' couldn't be converted to int.", line_i, self.lines[line_i], num_str); exit(1)
                        else: num = num_str
                        if num >= 2**self.hardware["data width"]: 
                            self.error(f"the value {num} exceeds the size of {self.hardware["data width"]} bits.", line_i, self.lines[line_i], dir_str)
                        if address in self.vals and self.vals[address] != num:
                            self.error(f"collision! the second directive is overwriting the first", line_i, f"{self.val_origins[address]}\n{self.lines[line_i]}")

                        self.vals[address] = num
                        self.val_origins[address] = self.lines[line_i]
                        address += 1
                else:
                    self.error("unrecognized directive.", line_i, self.lines[line_i])
                main_block.addressed_lines.pop((self.virt_addr, self.address))

        for block in main_block.children:
            self.decode_dirs(block)
        
    def assemble_program(self, main_block: Block):
        for (self.virt_addr, self.address), line in main_block.addressed_lines.items():
            line_i, inst = line
            mnemonic = inst[0]
            ops = inst[1:]

            # check operand structure, get operand nums, encode them into one binary string

            # check operand structure and get operand nums
            if mnemonic not in self.isa["syntax"]:
                self.error("unknown instruction.", line_i, self.lines[line_i], mnemonic)
            
            syntax = self.isa["syntax"][mnemonic]

            if isinstance(syntax, str):
                syntax = self.isa["syntax temp"][syntax]

            if len(syntax) != len(ops):
                self.error(f"'{mnemonic}' expects {len(syntax)} operand(s), but got {len(ops)}, perhaps you're missing commas.", line_i, self.lines[line_i])

            op_types = []
            op_type = ""
            for i, exp_op_type in enumerate(syntax):
                ops[i], op_type = self.parse_operand(ops[i], exp_op_type, self.isa["op types"], (self.address if self.virt_addr is None else self.virt_addr), line_i, self.lines[line_i])
                op_types.append(op_type)

            # convert ops to binary
            bin_ops = []
            if all(isinstance(op, int) for op in ops):
                for i, op in enumerate(ops):
                    op_size = op_types[i]["size"]
                    bin_ops.append(format(mask_num(op, op_size), f"0{op_size}b")) # pyright: ignore[reportArgumentType]

            # encode inst into one long bin str
            encodings = self.isa["encoding"][mnemonic]

            if isinstance(encodings, str):
                encodings: list = self.isa["encoding temp"][encodings]
            
            if "little" in self.settings.get("endian", ""):
                encodings.reverse()

            if opcode := self.isa.get("opcodes", {}).get(mnemonic):
                    opcode = opcode.replace("_", "")
                    try:
                        opcode: str = bin(int(str(opcode), 0))[2:]
                    except ValueError:
                        self.error("the opcode has no prefix but also contains leading zeros, leading zeros are only allowed with a prefix.", line_content=str(self.isa.get("opcodes", {}).get(mnemonic)))
                    opcode = opcode.zfill(self.hardware["opcode size"])

            for enc_i, encoding_str in enumerate(encodings):
                encoding_str: str = encoding_str.lower()
                org_encoding_str = encoding_str

                # Replace opcode
                for m in re.finditer(r"'(\d+\-\d+|\d+)?\(opcode\)", encoding_str):
                    if not opcode:
                        self.error(f"the encoding for '{mnemonic}' uses an opcode but no opcode definition was found.", line_i, self.lines[line_i], mnemonic)
                    
                    bit_range = m.group(1).split("-") if m.group(1) is not None else [self.hardware["opcode size"]]
                    start = int((bit_range[0] if len(bit_range) == 2 else 0))
                    end =   int((bit_range[1] if len(bit_range) == 2 else bit_range[0]))

                    encoding_str = encoding_str.replace(m.group(0), opcode[start:end])
                
                encoding_str = encoding_str.replace("_", "")

                # Replace ops
                for op_i, bin_op in enumerate(bin_ops):
                    for m in re.finditer(fr"'(\d+\-\d+|\d+)?\(op{op_i}\)", encoding_str):
                        bit_range = m.group(1).split("-") if m.group(1) is not None else [len(bin_op)]
                        start = int((bit_range[0] if len(bit_range) == 2 else 0))
                        end =   int((bit_range[1] if len(bit_range) == 2 else bit_range[0]))

                        encoding_str = encoding_str.replace(m.group(0), bin_op[start:end])

                    # last way to represent a op, looks like: aaaa1001bbbb where a is op1 and b is op2
                    op_letter = string.ascii_lowercase[op_i]
                    encoding_str = encoding_str.replace(op_letter*len(bin_op), bin_op)

                if not re.fullmatch(r"[10]+", encoding_str):
                    self.error(f"unable to convert the encoding of '{mnemonic}'.", line_i, f"org encoding:\n{org_encoding_str}\nconverted encoding:\n{encoding_str}")

                encoding_num = int(encoding_str, 2)
                self.mem_map[self.address] = encoding_num
                self.address += 1

        for block in main_block.children:
            self.assemble_program(block)
    

    def error(self, message: str, line_i: Optional[int] = None, line_content: Optional[str] = None, highlight: str = "", is_warning = False, fatal_error = True):
        # Skip warnings if disabled
        if is_warning and not self.show_warnings:
            return

        # Severity
        level_text = "Warning" if is_warning else "Error"
        level_color = (255, (not fatal_error)*80 + is_warning*160, 0)
        formatted_level = colored(level_text, level_color, attrs=["bold"])

        # Build context info
        location = ""
        location += f" in file {colored(self.current_file.name, (0xF4, 0xB2, 0x66), attrs=['underline'])}{' from the file ' + colored(self.parent_file.name, (0xF4, 0xB2, 0x66), attrs=['underline']) if self.parent_file is not None else ''}"
        
        # stage
        location += f" whilst {colored(STAGES[self.stage], (190, 255, 190))}"
        
        if line_i is not None:
            location += f" at line {colored(line_i+1, 'cyan')}"

        formatted_msg = colored(f">>> {message} <<<", "grey")

        # Print header
        print(f"{formatted_level}{location}:\n{formatted_msg}\n")

        # Print line content with highlighting
        if line_content:
            print(colored(line_content, (144,213,255)))
            if highlight and (idx := line_content.find(highlight)) >= 0:
                print((" " * idx) + colored("^" * len(highlight), "red"))

        # Exit on fatal error
        if not is_warning and fatal_error:
            exit(1)

    def replace_op_def(self, op: str, main_block: Block, line_i, depth = 0):
        """replaces vars and ops in this specific order: Local vars, Local labels, Global vars, Global labels. then checks if the op is still a label OR a var."""
        if depth == 30:
            self.error(f"the variable '{op}' is in a circiluar definition.", line_i, self.lines[line_i])
       
        # replace local definitions
        for name, definition in main_block.scope_definitions.items():
            op = re.sub(rf"\b{name}\b",str(definition), op)
        
        # replace global labels
        for name, value in self.global_labels.items():
            op = re.sub(rf"\b{name}\b", str(value), op)
        
        # replace global variables
        for name, definition in self.global_vars.items():
            op = re.sub(rf"\b{name}\b", definition, op)

        # recursively resolve if still containing variable names
        if any(re.search(rf"\b{name}\b", op) for name in main_block.scope_definitions) \
        or any(re.search(rf"\b{name}\b", op) for name in self.global_labels) \
        or any(re.search(rf"\b{name}\b", op) for name in self.global_vars):
            depth += 1
            op = self.replace_op_def(op, main_block, line_i, depth)

        return op

    def replace_variable(self, var: str, main_block: Block, line_i, depth = 0):
        if depth == 30:
            self.error(f"the variable '{var}' is in a circiluar definition.", line_i, self.lines[line_i])
        
        # replace local variables
        for name, definition in main_block.scope_vars.items():
            var = re.sub(rf"\b{name}\b", definition, var)

        # replace global variables
        for name, definition in self.global_vars.items():
            var = re.sub(rf"\b{name}\b", definition, var)

        # recursively resolve if still containing variable names
        if any(re.search(rf"\b{name}\b", var) for name in main_block.scope_vars) \
        or any(re.search(rf"\b{name}\b", var) for name in self.global_vars):
            depth += 1
            var = self.replace_variable(var, main_block, depth)

        return var
    
    # only replaces resolved labels
    def replace_label(self, label: str, main_block: Block):
        # replace local labels
        for name, value in main_block.scope_labels.items():
            if isinstance(value, int):
                label = re.sub(rf"\b{name}\b", str(value), label)

        # replace global labels
        for name, value in self.global_labels.items():
            if isinstance(value, int):
                label = re.sub(rf"\b{name}\b", str(value), label)

        return label


    def check_operand(self, op: str, exp_op_types, available_types: dict[str, dict], line_i, org_line):
        org_op = op
        
        if isinstance(exp_op_types, str):
            exp_op_types = [exp_op_types]
        
        if isinstance(op, int):
            exp_op_type = next(op_type for op_type in available_types.values() if exp_op_types[0] in op_type["aliases"]) 
            if exp_op_type["convertable"] and op >= 2**exp_op_type["size"]:
                self.error(f"the evaluated operand '{op}' is larger than its op type size.", line_i, self.lines[line_i])
            return

        already_matched = []
        expected = False
        op_type = None
        for name, Type in available_types.items():
            if (op_match := re.fullmatch(Type["re"], op)):
                if Type["convertable"] and int(op_match.group(1), 0) >= 2**Type["size"]:
                    self.error(f"operand '{op}' is outside of op type's '{name}' range.", line_i, org_line, org_op)
                if any(ignore_type in Type["aliases"] for ignore_type in already_matched):
                    continue
                op_type = Type

            if op_type is None:
                continue

            op_type_aliases: list = op_type["aliases"] 
            already_matched.append(op_type["aliases"][0])
        
            for exp_op_type in exp_op_types:
                if exp_op_type in ["op", "operand"] or exp_op_type in op_type_aliases:
                    expected = True
                    break
            op_type = None
        
        if not expected:
            self.error(f"Expected operand type '{" or ".join(exp_op_types)}', but got '{op_type_aliases}' or '{op}', original operand is '{org_op}'. possibly an undefined var.", line_i, org_line, org_op) # pyright: ignore[reportPossiblyUnboundVariable]

        if op_type is None:
            self.error(f"Unknown operand '{op}'.", line_i, org_line, org_op)
            exit(1)

    def parse_operand(self, op: str, exp_op_types, available_types: dict[str, dict], curr_address, line_i, org_line):
        # looks for variables first then global labels then local label
        org_op = op
        
        if isinstance(exp_op_types, str):
            exp_op_types = [exp_op_types]
 
        for exp_op_type in exp_op_types:
            if exp_op_type in DEFAULT_OP_TYPES["relative address"]["aliases"]:
                if isinstance(op, int):
                    op -= curr_address
                elif (m := re.fullmatch(DEFAULT_OP_TYPES["address"]["re"], op)):
                    op = int(m.group(1), 0) - curr_address
                break
        
        # if num was evaluated then just fit it into the size of the exp operand.
        if isinstance(op, int):
            for exp_op_type in exp_op_types:
                exp_op_type = next(op_type for op_type in available_types.values() if exp_op_type in op_type["aliases"])
                if exp_op_type["convertable"]:
                    op &= 2**exp_op_type["size"]-1
                    return op, exp_op_type

        if isinstance(op, str):
            op = op.lower()
        try:    
            already_matched = []
            expected = False
            op_type = None
            for name, Type in available_types.items():
                if (op_match := re.fullmatch(Type["re"], op)): # pyright: ignore[reportArgumentType, reportArgumentType, reportCallIssue]
                    if Type["convertable"] and int(op_match.group(1), 0) >= 2**Type["size"]:
                        self.error(f"operand '{op}' is outside of op type's '{name}' range.", line_i, org_line, org_op)
                    if any(ignore_type in Type["aliases"] for ignore_type in already_matched):
                        continue
                    op_type = Type

                if op_type is None:
                    continue

                op_type_aliases: list = op_type["aliases"] 
                already_matched.append(op_type_aliases[0])
            
                for exp_op_type in exp_op_types:
                    if exp_op_type in ["op", "operand"] or exp_op_type in op_type_aliases:
                        expected = True
                        break
                else:
                    op_type = None
                    continue
                break
            
            if not expected:
                self.error(f"Expected operand type '{" or ".join(exp_op_types)}', but got '{op_type_aliases}' or '{op}', original operand is '{org_op}'. possibly an undefined var.", line_i, org_line, org_op) # pyright: ignore[reportPossiblyUnboundVariable]
            
            if op_type is None:
                self.error(f"Unknown operand '{op}'.", line_i, org_line, org_op)
                exit(1)
         
            if op_type["convertable"]: 
                op = int(op_match.group(1), 0)  # pyright: ignore[reportPossiblyUnboundVariable, reportOptionalMemberAccess, reportAssignmentType] # pyright: ignore[reportOptionalMemberAccess]

        except IndexError:
            self.error(f"Regex for operand type '{exp_op_types[0]}' must capture a value in group(1).", line_i, org_line, org_op) 
        except ValueError:
            self.error(f"couldn't convert the operand '{op}' to int, are you sure it's convertable?", line_i, org_line, org_op)
        
        return op, op_type  # pyright: ignore[reportPossiblyUnboundVariable]
    
    
    def load_isa(self, raw_isa):
        isa = {}

        # --- Normalize ISA keys using ISA_KEYS ---
        for token, aliases in ISA_KEYS.items():
            for alias in aliases:
                if alias in raw_isa:
                    isa[token] = raw_isa[alias]
                    break
            else:
                if token in required_isa_keys:
                    self.error(f"Missing required isa key '{token}'")

        # --- Normalize hardware subkeys ---
        hw_raw = isa.get("hardware", {})
        hardware = {}
        for token, aliases in HARDWARE_KEYS.items():
            for alias in aliases:
                if alias in hw_raw:
                    hardware[token] = hw_raw[alias]
                    break
            else:
                if token in required_hw_keys:
                    self.error(f"Missing required hardware key '{token}'")

        isa["hardware"] = hardware
        
        if isinstance(hardware["regs"], int): hardware["regs"] = [f"r{i}" for i in range(hardware["regs"])]

        # --- Opcodes (optional) ---
        opcodes = isa.get("opcodes", {})
        if opcodes:
            if not "opcode size" in isa:
                self.error("if isa contains opcodes then it also needs to contain key called opcode size.")

            if not isinstance(opcodes, dict):
                self.error("opcodes must be a dictionary", line_content=str(opcodes))
            for name, expansion in opcodes.items():
                if not isinstance(name, str):
                    self.error(f"Opcode name '{name}' must be a string", line_content=str(name))
                if not isinstance(expansion, str):
                    self.error(f"Opcode '{name}' must be a binary string", line_content=str(expansion))

        # --- Syntax validation ---
        syntax = isa.get("syntax", {})
        if not isinstance(syntax, dict):
            self.error("Syntax must be a dictionary")
        for instr, ops in syntax.items():
            if not isinstance(ops, str) and not isinstance(ops, list):
                self.error(f"Syntax for '{instr}' must be a string or list of strings")
            if isinstance(ops, list):
                if not all(isinstance(op, str) for op in ops):
                    self.error(f"All elements in syntax list for '{instr}' must be strings")

        # --- Pseudo instructions (optional) ---
        pseudo = isa.get("pseudo", {})
        if pseudo:
            if not isinstance(pseudo, dict):
                self.error("Pseudo instructions must be a dictionary")
            for name, expansion in pseudo.items():
                if not isinstance(name, str):
                    self.error(f"Pseudo instruction name '{name}' must be a string")
                if not isinstance(expansion, list) or not all(isinstance(line, str) for line in expansion):
                    self.error(f"Pseudo instruction '{name}' must expand to a list of strings")
                if name in syntax and not isinstance(syntax[name], str) and not isinstance(syntax[name], list):
                    self.error(f"Pseudo instruction '{name}' has invalid syntax entry")

        # --- Encoding + template validation (optional) ---
        encoding = isa.get("encoding", {})
        templates = isa.get("encoding temp", {})

        if encoding and not isinstance(encoding, dict):
            self.error("Encodings must be a dictionary")
        if templates and not isinstance(templates, dict):
            self.error("Encoding templates must be a dictionary")

        inst_size = hardware.get("addr step size", 2)
        arc = hardware.get("arcitecture", ["", ""])[1] if isinstance(hardware.get("arcitecture"), list) else hardware.get("arcitecture", "")

        for instr, enc in encoding.items():
            if instr not in syntax:
                self.error(f"Encoding contains unknown instruction '{instr}'")

            if isinstance(enc, str):  # Template reference or direct encoding
                if enc in templates:
                    template_enc = templates[enc]
                    if not isinstance(template_enc, list) or not all(isinstance(e, str) for e in template_enc):
                        self.error(f"Encoding template '{enc}' must be a list of strings")
                elif not re.match(r"^[01a-zA-Z_()']+$", enc):
                    self.error(f"Encoding '{enc}' for '{instr}' is not a valid template or encoding string")
            elif isinstance(enc, list):
                if not all(isinstance(e, str) for e in enc):
                    self.error(f"All parts of encoding for '{instr}' must be strings")
                if arc == "RISC" and len(enc) != inst_size:
                    self.error(f"Encoding for '{instr}' must be {inst_size} entries long for RISC")
            else:
                self.error(f"Encoding for '{instr}' must be a string or list")

        return isa, isa["hardware"]


if __name__ == "__main__":
    main()