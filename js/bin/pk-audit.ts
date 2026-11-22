#!/usr/bin/env node
// pk-audit: K5 (e) axe baseline over the pages of a module (contract/specimen.md).
import { auditMain } from "../src/conform/cli.ts";

process.exitCode = await auditMain(process.argv.slice(2));
