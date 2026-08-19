function summary = runFaultCampaign(resultsDir, trialsPerFault, horizon)
%RUNFAULTCAMPAIGN Public entry point for the Simulink-executed campaign.
%   All published trial and transition aggregates come from root outports in
%   SimulationOutput.yout.  Standalone +isr functions are used only by
%   runSimulinkFaultCampaign as stepwise comparison oracles.

arguments
    resultsDir (1,1) string = ""
    trialsPerFault (1,1) double {mustBeInteger, mustBeGreaterThanOrEqual(trialsPerFault, 100)} = 120
    horizon (1,1) double {mustBeInteger, mustBeGreaterThanOrEqual(horizon, 40)} = 80
end

summary = runSimulinkFaultCampaign(resultsDir, trialsPerFault, horizon);
end
