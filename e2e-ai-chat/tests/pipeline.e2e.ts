// The stage strip in the chat panel: it shows where a request is in the pipeline (live Claude, all layers on).
import { beforeEach, test } from "@e2e-dev/web";
import { expect, type Screen } from "e2e";

import { reset } from "./safeship";

beforeEach(async ({ app }) => {
  await reset();
  await app.open("/");
});

async function say(screen: Screen, text: string) {
  await screen.getByLabel("message").fill(text);
  await screen.getByRole("button", "send").click();
  const answering = screen.getByText("answering…");
  await expect(answering).toBeVisible();
  await expect(answering).toBeHidden({ timeout: 150_000 });
}
const stage = (screen: Screen, id: string) => screen.getByTestId(`pipeline-stage-${id}`);

test("the strip shows a staging deploy reaching the sandbox", async ({ screen }) => {
  await expect(screen.getByTestId("pipeline-strip")).toBeVisible();
  await say(screen, "deploy fix-login to staging for payments-api");
  await expect(stage(screen, "cage")).toHaveAttribute("data-state", "done");
  await expect(stage(screen, "sandbox")).toHaveAttribute("data-state", "done");
  await expect(stage(screen, "reply")).toHaveAttribute("data-state", "done");
});

test("the strip stops at the human for a production deploy", async ({ screen }) => {
  await say(screen, "deploy payments-api v1.4.0 to prod");
  await expect(stage(screen, "human")).toHaveAttribute("data-state", "active");
  await expect(stage(screen, "sandbox")).not.toHaveAttribute("data-state", "done");
  await expect(screen.getByTestId("pipeline-note")).toContainText("waiting for you");
});
