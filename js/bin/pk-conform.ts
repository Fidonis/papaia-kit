#!/usr/bin/env node
// pk-conform: K5 browser check of a module's specimen page against the kit (contract/specimen.md).
import { conformMain } from "../src/conform/cli.ts";

process.exitCode = await conformMain(process.argv.slice(2));
