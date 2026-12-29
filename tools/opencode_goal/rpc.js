// Portable OpenCode RPC definition shared by the server and terminal plugin.
export const GoalStatus = {
  id: "local-ai-hub.goal",
  methods: {},
  events: {
    status: {
      schema: {
        type: "object",
        properties: {
          sessionID: { type: "string" },
          status: { type: "string" },
          reason: { type: "string" },
          turns: { type: "integer" },
          maxTurns: { type: "integer" },
        },
        required: ["sessionID", "status"],
        additionalProperties: false,
      },
    },
  },
}
