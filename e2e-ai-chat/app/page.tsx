import { Suspense } from "react";
import { connection } from "next/server";
import { managed } from "@/lib/access";
import { ManagedConsole } from "@/components/managed-console";
import { Console } from "@/components/console";
import { MODEL, MODELS } from "@/lib/agent";

export default function HomePage() {
  return (
    <Suspense fallback={<p className="p-6">Loading SafeShip…</p>}>
      <Workspace />
    </Suspense>
  );
}
async function Workspace() {
  await connection();
  if (managed()) return <ManagedConsole model={MODEL} models={[...MODELS]} />;
  return <Console model={MODEL} models={[...MODELS]} />;
}
