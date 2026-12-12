import { Console } from "@/components/console";
import { MODEL, MODELS } from "@/lib/agent";

export default function HomePage() {
  return <Console model={MODEL} models={[...MODELS]} />;
}
