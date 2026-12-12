import { Suspense } from "react";
import { connection } from "next/server";
import { managed } from "@/lib/access";
import { ManagedConsole } from "@/components/managed-console";
import { Console, ConsoleSkeleton } from "@/components/console";
import { MODEL, MODELS } from "@/lib/agent";

export default function HomePage() {
  return (
    <Suspense fallback={<div className="p-6"><ConsoleSkeleton /></div>}>
      <Workspace />
    </Suspense>
  );
}
async function Workspace() {
  await connection();
  if (managed()) return <ManagedConsole model={MODEL} models={[...MODELS]} />;
  return <Console model={MODEL} models={[...MODELS]} />;
}
