/* Copy to config.js. The OAuth client ID is public information (Google says so); the client SECRET never goes in this file. */
window.LP_CONFIG = {
  client_id: "YOUR-CLIENT-ID.apps.googleusercontent.com",
  spreadsheet_id: "",                       // optional: pre-fill the sheet id
  compliance: { packs: "strict", personal_email: "review", retention_days: 90, default_country: "", allow_terms_violating_sources: "false" }
};
