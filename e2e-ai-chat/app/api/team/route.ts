import { switchTeam } from "@/lib/cage";
import { post } from "@/lib/route";

export const POST = post((body) => switchTeam(body.teamId));
