import { GoalStatus } from "./rpc.js"

export default {
  id: "local-ai-hub.goal",
  setup(ctx) {
    return ctx.client.rpc(GoalStatus).events.on("status", ({ data }) => {
      const { sessionID, status, reason, turns, maxTurns } = data
      // RPC subscribers can receive events for other workspaces.
      if (!ctx.data.session.get(sessionID)) return
      const progress = Number.isInteger(turns) && Number.isInteger(maxTurns) ? ` · ${turns}/${maxTurns}` : ""
      ctx.ui.toast.show({
        sessionID,
        title: "Local AI Hub",
        message: status === "NO_GOAL" ? "No goal for this session" : `${status}${progress}${reason ? " · " + reason : ""}`,
        variant: "info",
      })
    })
  },
}
