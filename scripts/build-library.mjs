import {existsSync} from 'node:fs';
import {resolve} from 'node:path';
import {execFileSync} from 'node:child_process';
const local = resolve(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const python = existsSync(local) ? local : (process.platform === 'win32' ? 'python' : 'python3');
execFileSync(python, ['-B', 'build_library.py'], {stdio:'inherit'});
