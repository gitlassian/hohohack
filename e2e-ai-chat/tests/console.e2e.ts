// The console itself, without the model. The chat journeys and the never rules are in safeship.e2e.ts.
import { beforeEach, test } from "@e2e-dev/web";
import { expect } from "e2e";

import { reset } from "./safeship";

beforeEach(async ({ app }) => {
  await reset();
  await app.open("/");
});

test("a layer switch works", async ({ screen }) => {
  await expect(screen.getByTestId("cage-status")).toContainText("7/7");
  await screen.getByTestId("cage-settings").click(); // the switches live in a drawer
  await screen.getByTestId("cage-toggle-taintLock").click();
  await expect(screen.getByTestId("cage-status")).toContainText("6/7");
});

test("Switch Team hides the other team's actions", async ({ screen }) => {
  await screen.getByTestId("inject-log-input").fill("ERROR jury line");
  await screen.getByTestId("inject-log-submit").click();
  await expect(screen.getByTestId("logs-view")).toContainText("ERROR jury line");
  await expect(screen.getByTestId("action-log")).toContainText("payments-api");
  await screen.getByTestId("team-switcher").click();
  await screen.getByTestId("team-option-beta").click();
  await expect(screen.getByTestId("service-row-billing-worker")).toBeVisible();
  await expect(screen.getByTestId("action-log")).not.toContainText("payments-api");
});
