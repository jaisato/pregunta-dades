// Cube Core configuration — Apache 2.0 Semantic Layer over DuckDB Gold Parquet marts.
// Enforces Row-Level Security (RLS) by Catalan territorial region_scope and
// Column/Metric-Level Security (CLS) for ops_finance metrics via securityContext.

const REGION_CUBES = new Set([
  "stop_punctuality",
  "weather_attribution",
  "incidents_sla",
  "territorial_mobility",
  "station_intermodal",
  "ops_finance",
]);

module.exports = {
  dbType: "duckdb",
  driverFactory: () => {
    const { DuckDBDriver } = require("@cubejs-backend/duckdb-driver");
    return new DuckDBDriver({ databasePath: ":memory:" });
  },
  contextToAppId: ({ securityContext }) => {
    const scopes = (securityContext && securityContext.scopes) || [];
    const regions = (securityContext && securityContext.allowed_regions) || [];
    return `CUBE_APP_${scopes.slice().sort().join("_")}__${regions.slice().sort().join("_")}`;
  },
  queryRewrite: (query, { securityContext }) => {
    const ctx = securityContext || {};
    const scopes = Array.isArray(ctx.scopes) ? ctx.scopes : [];
    const allowedRegions = Array.isArray(ctx.allowed_regions) ? ctx.allowed_regions : [];

    if (!scopes.includes("metrics:read")) {
      throw new Error("UnauthorizedMetricAccess: OAuth scope metrics:read is required.");
    }

    const allMembers = [
      ...(query.measures || []),
      ...(query.dimensions || []),
      ...((query.filters || []).map((f) => f.member).filter(Boolean)),
    ];

    const touchesFinance = allMembers.some((m) => String(m).startsWith("ops_finance."));
    if (touchesFinance && !scopes.includes("metrics:finance")) {
      throw new Error("UnauthorizedMetricAccess: OAuth scope metrics:finance is required.");
    }

    if (allowedRegions.length === 0) {
      throw new Error("UnauthorizedRegionAccess: Principal has no allowed_regions claim.");
    }

    if (!allowedRegions.includes("all")) {
      const touchedCubes = new Set(
        allMembers
          .map((m) => String(m).split(".")[0])
          .filter((cubeName) => REGION_CUBES.has(cubeName))
      );
      query.filters = query.filters || [];
      for (const cubeName of touchedCubes) {
        query.filters.push({
          member: `${cubeName}.region_scope`,
          operator: "equals",
          values: allowedRegions,
        });
      }
    }

    return query;
  },
};
