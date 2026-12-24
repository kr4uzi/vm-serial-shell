#!/usr/bin/env python3
"""Checks that pesh.exe can load on Windows 7 SP1 and WinPE 3.1: every DLL and function it imports (also delay-loaded
ones) must be exported by Windows 7's own DLLs, and its subsystem version must be 6.1 or lower. A Universal CRT DLL
(ucrtbase.dll, api-ms-win-crt-*.dll; on Windows 7 only with KB2999226, never in WinPE 3.x) gets its own message.

  python3 -I pecheck.py FILE...                    check against win7/<arch>.txt (arch from the PE header)
  python3 -I pecheck.py --list FILE...             print the imports and versions, check nothing
  python3 -I pecheck.py --exports DLL... > LIST    print a list of the DLLs' exports in the format of win7/*.txt

The lists in win7/ come from a real Windows 7 SP1 (see their header). Standard library only: no objdump needed."""
import argparse, pathlib, struct, sys

HERE = pathlib.Path(__file__).resolve().parent
LISTS = HERE / 'win7'
MACHINES = {0x8664: 'x64', 0x14c: 'x86'}
WIN7 = (6, 1)


class PE:
    def __init__(self, path):
        self.path = path
        self.data = data = pathlib.Path(path).read_bytes()
        if data[:2] != b'MZ':
            raise ValueError(f'{path}: not a PE file')
        pe = struct.unpack_from('<I', data, 0x3c)[0]
        if data[pe:pe + 4] != b'PE\0\0':
            raise ValueError(f'{path}: not a PE file')
        machine, sections, _, _, _, optional_size, _ = struct.unpack_from('<HHIIIHH', data, pe + 4)
        self.machine = MACHINES.get(machine, hex(machine))
        opt = pe + 24
        magic = struct.unpack_from('<H', data, opt)[0]
        self.pe32plus = magic == 0x20b
        self.image_base = struct.unpack_from('<Q', data, opt + 24)[0] if self.pe32plus else struct.unpack_from('<I', data, opt + 28)[0]
        self.os_version = struct.unpack_from('<HH', data, opt + 40)
        self.subsystem_version = struct.unpack_from('<HH', data, opt + 48)
        count_at = opt + (108 if self.pe32plus else 92)
        count = struct.unpack_from('<I', data, count_at)[0]
        self.dirs = [struct.unpack_from('<II', data, count_at + 4 + 8 * i) for i in range(count)]
        table = opt + optional_size
        self.sections = []
        for i in range(sections):
            vsize, va, raw_size, raw = struct.unpack_from('<IIII', data, table + 40 * i + 8)
            self.sections.append((va, max(vsize, raw_size), raw))

    def offset(self, rva):
        for va, size, raw in self.sections:
            if va <= rva < va + size:
                return rva - va + raw
        raise ValueError(f'{self.path}: RVA {rva:#x} outside the sections')

    def u32(self, rva):
        return struct.unpack_from('<I', self.data, self.offset(rva))[0]

    def string(self, rva):
        at = self.offset(rva)
        return self.data[at:self.data.index(b'\0', at)].decode('ascii', 'replace')

    def directory(self, index):
        return self.dirs[index] if index < len(self.dirs) else (0, 0)

    def thunks(self, rva):
        """the names (or '#ordinal') of an import lookup table"""
        size, flag = (8, 1 << 63) if self.pe32plus else (4, 1 << 31)
        names = []
        while True:
            value = struct.unpack_from('<Q' if self.pe32plus else '<I', self.data, self.offset(rva))[0]
            if not value:
                return names
            names.append(f'#{value & 0xffff}' if value & flag else self.string((value & 0x7fffffff) + 2))
            rva += size

    def imports(self):
        """[(dll, function, delay-loaded)]"""
        found = []
        rva, size = self.directory(1)
        while rva and size:
            lookup, _, _, name, address = struct.unpack_from('<IIIII', self.data, self.offset(rva))
            if not name:
                break
            dll = self.string(name)
            found += [(dll, f, False) for f in self.thunks(lookup or address)]
            rva += 20
        rva, size = self.directory(13)
        while rva and size:
            attributes, name, _, _, lookup = struct.unpack_from('<IIIII', self.data, self.offset(rva))
            if not name:
                break
            base = 0 if attributes & 1 else self.image_base  # old delay-load descriptors hold VAs
            dll = self.string(name - base)
            found += [(dll, f, True) for f in self.thunks(lookup - base)]
            rva += 32
        return found

    def exports(self):
        rva, size = self.directory(0)
        if not rva:
            return []
        count, names = self.u32(rva + 24), self.u32(rva + 32)  # NumberOfNames, AddressOfNames
        return [self.string(self.u32(names + 4 * i)) for i in range(count)]


def load_list(arch):
    exports, dll = {}, None
    for line in (LISTS / f'{arch}.txt').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('['):
            dll = line.strip('[]').lower()
            exports[dll] = set()
        else:
            exports[dll].add(line)
    return exports


def is_ucrt(dll):
    dll = dll.lower()
    return dll.startswith('api-ms-win-crt-') or dll.startswith('ucrtbase')


def check(path):
    pe = PE(path)
    problems = []
    if pe.machine not in MACHINES.values():
        return [f'machine {pe.machine}: only x64 and x86 are checked']
    if tuple(pe.subsystem_version) > WIN7:
        problems.append('subsystem version %d.%d: Windows 7 is 6.1 and refuses to start it' % pe.subsystem_version)
    known = load_list(pe.machine)
    ucrt = sorted({dll for dll, _, _ in pe.imports() if is_ucrt(dll)})
    if ucrt:
        problems.append('imports the Universal CRT (' + ', '.join(ucrt) + '), which Windows 7 lacks without KB2999226 and '
                        'WinPE 3.x always lacks: build with an msvcrt toolchain (see build.py)')
    for dll, function, delayed in pe.imports():
        if is_ucrt(dll):
            continue
        how = ' (delay-loaded)' if delayed else ''
        if dll.lower() not in known:
            problems.append(f'{dll}!{function}{how}: {dll} is not in {LISTS.name}/{pe.machine}.txt')
        elif function.startswith('#'):
            problems.append(f'{dll}!{function}{how}: imported by ordinal, which cannot be checked')
        elif function not in known[dll.lower()]:
            problems.append(f'{dll}!{function}{how}: not exported by Windows 7 SP1')
    return problems


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('files', nargs='+', type=pathlib.Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true', help='print the imports, check nothing')
    mode.add_argument('--exports', action='store_true', help='print the exports of the given DLLs as a list')
    a = p.parse_args()

    if a.exports:
        for path in a.files:
            print(f'[{path.name.lower()}]')
            print('\n'.join(sorted(set(PE(path).exports()))))
        return
    failed = False
    for path in a.files:
        if a.list:
            pe = PE(path)
            print(f'{path}: {pe.machine}, subsystem %d.%d, OS %d.%d' % (*pe.subsystem_version, *pe.os_version))
            for dll, function, delayed in pe.imports():
                print(f'  {dll}!{function}' + (' (delay-loaded)' if delayed else ''))
            continue
        problems = check(path)
        failed |= bool(problems)
        print(f'{path}: ' + ('NOT loadable on Windows 7' if problems else 'loads on Windows 7 SP1 / WinPE 3.1 (imports checked)'))
        for problem in problems:
            print(f'  {problem}')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
