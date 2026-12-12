import { confirmAction } from "@/lib/cage";
import { post } from "@/lib/route";

export const POST = post((body) => confirmAction(body.approvalId, body.approvalHash, body.decision));
