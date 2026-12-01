import assert from "node:assert/strict"
import test from "node:test"

import { makeGoalController } from "../../tools/opencode_goal/index.js"

function controllerWithRejectedTaskCreation(capturedTaskIds) {
  const state = new Map()
  const ctx = {
    storage: {
      get: async (key) => state.get(key),
      set: async (key, value) => state.set(key, value),
    },
    session: {
      get: async () => ({ location: { directory: "C:\\workspace" } }),
      prompt: async () => { throw new Error("unexpected prompt") },
    },
    client: { session: { interrupt: async () => ({}) } },
  }
  return makeGoalController(ctx, {
    resolveRoot: async (value) => value,
    createTaskImpl: async (goal) => {
      capturedTaskIds.push(goal.taskId)
      return { success: false }
    },
  })
}

test("auto-created task id is stable per authenticated OpenCode session", async () => {
  const sessionId = "ses_0123456789abcdef"
  const capturedTaskIds = []
  const spec = { goal: "Inspect session", criteria: ["report evidence"],
    verified_execution: { version: 1, units: { "report evidence": { evidence_type: "source_review" } } } }

  for (let attempt = 0; attempt < 2; attempt += 1) {
    const controller = controllerWithRejectedTaskCreation(capturedTaskIds)
    await assert.rejects(
      controller.start(sessionId, spec),
      /Agent OS task creation was not confirmed/,
    )
  }
  await assert.rejects(
    controllerWithRejectedTaskCreation(capturedTaskIds).start("ses_fedcba9876543210", spec),
    /Agent OS task creation was not confirmed/,
  )

  assert.equal(capturedTaskIds.length, 3)
  assert.equal(capturedTaskIds[0], capturedTaskIds[1])
  assert.notEqual(capturedTaskIds[0], capturedTaskIds[2])
  assert.match(capturedTaskIds[0], /^goal-[a-f0-9]{64}$/)
  assert.equal(capturedTaskIds[0].includes(sessionId), false)
})
