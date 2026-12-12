import { injectLog } from "@/lib/cage";
import { post } from "@/lib/route";

export const POST = post((body) => injectLog(body.service, body.line));
