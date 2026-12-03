import { createHash, randomBytes } from "node:crypto";
import { customAlphabet } from "nanoid";

const alpha = customAlphabet("0123456789abcdefghijklmnopqrstuvwxyz", 16);

export const newId = (prefix: string) => `${prefix}_${alpha()}`;
export const newSecret = (prefix: string) => `${prefix}_${randomBytes(24).toString("base64url")}`;
export const sha256 = (s: string) => createHash("sha256").update(s).digest("hex");
