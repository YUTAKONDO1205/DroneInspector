function modelPath = buildPerceptionSpeedMIL(modelPath)
%BUILDPERCEPTIONSPEEDMIL Closed perception-to-speed loop over measured tuples.
%   The traverse speed selects which measured degradation condition the next
%   capture is drawn from, the quality gate and decision-margin monitor read
%   that capture, and the supervisor's outcome sets the next speed.  The loop
%   is closed through a unit delay, so there is no algebraic loop.
%
%   No vehicle dynamics, mass, thrust, or aerodynamic term appears anywhere.
%   Speed enters only as the selector between three conditions for which real
%   (V, C, clipped fraction, score) tuples were measured -- clean,
%   motion_blur_15 and motion_blur_25 -- and as a dimensionless traversal
%   cost.  Time is reported in units of the time needed to cross one station
%   spacing at maximum speed, so no metric distance or duration is asserted.
%
%   Root input vector (width 25):
%     1  station index
%     2  ground-truth label
%     3-6    V, C, clipped fraction, score for the clean condition
%     7-10   the same four for motion_blur_15
%     11-14  the same four for motion_blur_25
%     15 delta                16 margin_min          17 reset
%     18 mode (0 constant speed, 1 perception-aware)
%     19 v_max               20 v_min
%     21 band threshold 1    22 band threshold 2
%     23 quality exponent a  24 score exponent b
%     25 re-observation cost tau
%     26 hold length K: stations held at v_min after a re-observation

arguments
    modelPath (1,1) string = ""
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(modelPath) == 0
    modelPath = fullfile(matlabDir, "models", "perception_speed.slx");
end
modelDir = fileparts(modelPath);
if ~isfolder(modelDir), mkdir(modelDir); end
cacheDir = fullfile(matlabDir, "results", "slcache");
codegenDir = fullfile(matlabDir, "results", "codegen");
if ~isfolder(cacheDir), mkdir(cacheDir); end
if ~isfolder(codegenDir), mkdir(codegenDir); end
Simulink.fileGenControl("set", "CacheFolder", cacheDir, "CodeGenFolder", codegenDir);

mdl = "perception_speed";
if bdIsLoaded(mdl), close_system(mdl, 0); end
if isfile(modelPath), delete(modelPath); end
load_system("simulink");
new_system(mdl);
set_param(mdl, "Solver", "FixedStepDiscrete", "FixedStep", "1", ...
    "StopTime", "10", "SaveOutput", "on", "OutputSaveName", "yout", ...
    "SaveFormat", "Dataset", "SignalLogging", "off", ...
    "Description", "Perception-aware speed loop over measured degradation tuples.");

add_block("simulink/Sources/In1", mdl + "/01 Station Replay Input", ...
    "Position", [25 330 55 350], "PortDimensions", "26", "Interpolate", "off");
add_block("simulink/Signal Routing/Demux", mdl + "/Input Decode", ...
    "Outputs", "26", "Position", [95 40 100 640]);
add_line(mdl, "01 Station Replay Input/1", "Input Decode/1", "autorouting", "on");

speedPath = mdl + "/02 Speed Band Selector";
add_block("simulink/User-Defined Functions/MATLAB Function", speedPath, ...
    "Position", [175 480 340 570]);
setScript(speedPath, speedBandScript());
set_param(speedPath, "AttributesFormatString", ...
    "band 1 clean / 2 mb15 / 3 mb25\nfaster traverse -> blurrier capture");

selectPath = mdl + "/03 Observation Select";
add_block("simulink/User-Defined Functions/MATLAB Function", selectPath, ...
    "Position", [390 120 545 400]);
setScript(selectPath, observationSelectScript());
set_param(selectPath, "AttributesFormatString", ...
    "picks one measured tuple\nno synthetic pixel model");

qPath = mdl + "/04 q_image Circuit";
createQualityCircuit(qPath);
set_param(qPath, "Position", [600 90 790 215], ...
    "AttributesFormatString", "Eq.(1), identical constants to inspection_mil");

monitorPath = mdl + "/05 Decision-Margin Monitor";
createMonitorCircuit(monitorPath);
set_param(monitorPath, "Position", [600 260 800 400], ...
    "AttributesFormatString", "|s-delta| < margin_min");

add_block("simulink/Logic and Bit Operations/Logical Operator", ...
    mdl + "/06 Fusion OR", "Operator", "OR", "Inputs", "2", ...
    "Position", [860 175 900 215]);

supervisorPath = mdl + "/07 Supervisor and Speed Law";
add_block("simulink/User-Defined Functions/MATLAB Function", supervisorPath, ...
    "Position", [960 120 1180 470]);
setScript(supervisorPath, supervisorSpeedScript());
set_param(supervisorPath, "AttributesFormatString", ...
    "N_max = 2 re-observations\nv_next = v_max q^a (1-s)^b");

add_block("simulink/Discrete/Unit Delay", mdl + "/Speed Feedback", ...
    "InitialCondition", "0", "SampleTime", "1", ...
    "Position", [640 590 700 630], "Orientation", "left");

% Speed selector inputs: delayed speed, reset, v_max, thresholds.
add_line(mdl, "Speed Feedback/1", "02 Speed Band Selector/1", "autorouting", "on");
add_line(mdl, "Input Decode/17", "02 Speed Band Selector/2", "autorouting", "on");
add_line(mdl, "Input Decode/19", "02 Speed Band Selector/3", "autorouting", "on");
add_line(mdl, "Input Decode/21", "02 Speed Band Selector/4", "autorouting", "on");
add_line(mdl, "Input Decode/22", "02 Speed Band Selector/5", "autorouting", "on");

% Observation selection: band plus the twelve measured values.
add_line(mdl, "02 Speed Band Selector/2", "03 Observation Select/1", "autorouting", "on");
for k = 1:12
    add_line(mdl, "Input Decode/" + string(k + 2), ...
        "03 Observation Select/" + string(k + 1), "autorouting", "on");
end

add_line(mdl, "03 Observation Select/1", "04 q_image Circuit/1", "autorouting", "on");
add_line(mdl, "03 Observation Select/2", "04 q_image Circuit/2", "autorouting", "on");
add_line(mdl, "03 Observation Select/3", "04 q_image Circuit/3", "autorouting", "on");
add_line(mdl, "03 Observation Select/4", "05 Decision-Margin Monitor/1", "autorouting", "on");
add_line(mdl, "Input Decode/15", "05 Decision-Margin Monitor/2", "autorouting", "on");
add_line(mdl, "Input Decode/16", "05 Decision-Margin Monitor/3", "autorouting", "on");
add_line(mdl, "04 q_image Circuit/2", "06 Fusion OR/1", "autorouting", "on");
add_line(mdl, "05 Decision-Margin Monitor/3", "06 Fusion OR/2", "autorouting", "on");

% Supervisor inputs.
supervisorSources = [ ...
    "06 Fusion OR/1"; "05 Decision-Margin Monitor/1"; "Input Decode/2"; ...
    "04 q_image Circuit/1"; "03 Observation Select/4"; "Input Decode/18"; ...
    "Input Decode/17"; "02 Speed Band Selector/1"; "Input Decode/19"; ...
    "Input Decode/20"; "Input Decode/23"; "Input Decode/24"; "Input Decode/25"; ...
    "Input Decode/26"];
for k = 1:numel(supervisorSources)
    add_line(mdl, supervisorSources(k), ...
        "07 Supervisor and Speed Law/" + string(k), "autorouting", "on");
end
add_line(mdl, "07 Supervisor and Speed Law/6", "Speed Feedback/1", "autorouting", "on");

outputs = { ...
    "speed", "02 Speed Band Selector/1"; ...
    "band", "02 Speed Band Selector/2"; ...
    "q_image", "04 q_image Circuit/1"; ...
    "quality_reject", "04 q_image Circuit/2"; ...
    "score", "03 Observation Select/4"; ...
    "class_positive", "05 Decision-Margin Monitor/1"; ...
    "margin_reject", "05 Decision-Margin Monitor/3"; ...
    "fused_reject", "06 Fusion OR/1"; ...
    "transition_id", "07 Supervisor and Speed Law/1"; ...
    "silent_miss", "07 Supervisor and Speed Law/2"; ...
    "advance", "07 Supervisor and Speed Law/3"; ...
    "time_increment", "07 Supervisor and Speed Law/4"; ...
    "reobs_count", "07 Supervisor and Speed Law/5"; ...
    "next_speed", "07 Supervisor and Speed Law/6"; ...
    "referred", "07 Supervisor and Speed Law/7"};
for k = 1:size(outputs, 1)
    y = 60 + 40 * (k - 1);
    add_block("simulink/Sinks/Out1", mdl + "/" + outputs{k, 1}, ...
        "Port", num2str(k), "Position", [1290 y 1320 y+14]);
    lineHandle = add_line(mdl, outputs{k, 2}, outputs{k, 1} + "/1", ...
        "autorouting", "on");
    set_param(lineHandle, "Name", outputs{k, 1});
end

annotate(mdl, [25 10 900 55], ...
    "CLOSED LOOP: speed -> capture condition -> measured tuple -> q and margin -> supervisor -> next speed");
annotate(mdl, [25 660 900 700], ...
    "Speed selects among measured conditions only. No vehicle dynamics, no metric distance, no wall-clock duration.");

set_param(mdl, "ZoomFactor", "FitSystem");
set_param(mdl, "SimulationCommand", "update");
save_system(mdl, modelPath);
close_system(mdl, 0);
fprintf("[model] generated %s\n", modelPath);
end

% ------------------------------------------------------------------------
function script = speedBandScript()
script = strjoin([ ...
"function [v,band] = fcn(vPrev,reset,vMax,band1,band2)"
"%#codegen"
"if reset ~= 0"
"    v = vMax;"
"else"
"    v = vPrev;"
"end"
"if v <= band1"
"    band = 1;"
"elseif v <= band2"
"    band = 2;"
"else"
"    band = 3;"
"end"
"end"], newline);
end

function script = observationSelectScript()
script = strjoin([ ...
"function [V,C,clip,score] = fcn(band,V1,C1,K1,S1,V2,C2,K2,S2,V3,C3,K3,S3)"
"%#codegen"
"if band <= 1"
"    V = V1; C = C1; clip = K1; score = S1;"
"elseif band <= 2"
"    V = V2; C = C2; clip = K2; score = S2;"
"else"
"    V = V3; C = C3; clip = K3; score = S3;"
"end"
"end"], newline);
end

function script = supervisorSpeedScript()
script = strjoin([ ...
"function [transitionId,silentMiss,advance,timeIncrement,reobsCount,vNext,referred] = fcn(reject,classPositive,label,q,score,mode,reset,v,vMax,vMin,expA,expB,tau,holdK)"
"%#codegen"
"persistent retry hold"
"if isempty(retry), retry = 0; end"
"if isempty(hold), hold = 0; end"
"if reset ~= 0"
"    retry = 0; hold = 0;"
"    transitionId = 0; silentMiss = 0; advance = 0; timeIncrement = 0;"
"    reobsCount = 0; vNext = vMax; referred = 0;"
"    return"
"end"
"silentMiss = 0; referred = 0;"
"if reject ~= 0 && retry < 2"
"    retry = retry + 1;"
"    hold = holdK;"
"    transitionId = 6;"
"    advance = 0;"
"    timeIncrement = tau;"
"    vNext = vMin;"
"else"
"    if reject ~= 0"
"        transitionId = 7;"
"        referred = 1;"
"    elseif classPositive ~= 0"
"        transitionId = 8;"
"    else"
"        transitionId = 9;"
"        if label ~= 0"
"            silentMiss = 1;"
"        end"
"    end"
"    retry = 0;"
"    advance = 1;"
"    if v > 0"
"        timeIncrement = 1 / v;"
"    else"
"        timeIncrement = 0;"
"    end"
"    if mode ~= 0"
"        if hold > 0"
"            hold = hold - 1;"
"            vNext = vMin;"
"        else"
"            target = vMax * (q ^ expA) * ((1 - score) ^ expB);"
"            if target > vMax, target = vMax; end"
"            if target < vMin, target = vMin; end"
"            vNext = target;"
"        end"
"    else"
"        vNext = vMax;"
"    end"
"end"
"reobsCount = retry;"
"end"], newline);
end

% ------------------------------------------------------------------------
function createQualityCircuit(path)
add_block("simulink/Ports & Subsystems/Subsystem", path);
Simulink.SubSystem.deleteContents(path);
add_block("simulink/Ports & Subsystems/In1", path + "/Laplacian variance V", "Port", "1", "Position", [20 30 50 44]);
add_block("simulink/Ports & Subsystems/In1", path + "/RMS contrast C", "Port", "2", "Position", [20 90 50 104]);
add_block("simulink/Ports & Subsystems/In1", path + "/clip fraction", "Port", "3", "Position", [20 150 50 164]);
add_block("simulink/Math Operations/Gain", path + "/divide Vref", "Gain", "1/10.142954279589901", "Position", [75 22 145 52]);
add_block("simulink/Discontinuities/Saturation", path + "/sharp clamp", "UpperLimit", "1", "LowerLimit", "1e-9", "Position", [170 20 230 54]);
add_block("simulink/Math Operations/Gain", path + "/divide Cref", "Gain", "1/0.019227809594786666", "Position", [75 82 145 112]);
add_block("simulink/Discontinuities/Saturation", path + "/contrast clamp", "UpperLimit", "1", "LowerLimit", "1e-9", "Position", [170 80 230 114]);
add_block("simulink/Math Operations/Gain", path + "/divide Tclip", "Gain", "1/0.1", "Position", [75 142 145 172]);
add_block("simulink/Sources/Constant", path + "/one", "Value", "1", "Position", [90 195 120 215]);
add_block("simulink/Math Operations/Sum", path + "/one minus clipped", "Inputs", "+-", "Position", [180 145 205 175]);
add_block("simulink/Discontinuities/Saturation", path + "/exposure clamp", "UpperLimit", "1", "LowerLimit", "1e-9", "Position", [275 142 335 176]);
add_block("simulink/Math Operations/Product", path + "/geometric product", "Inputs", "***", "Position", [380 60 415 135]);
add_block("simulink/User-Defined Functions/Fcn", path + "/cube root", "Expr", "u^(1/3)", "Position", [455 82 525 116]);
add_block("simulink/Sources/Constant", path + "/q min", "Value", "0.98", "Position", [520 155 570 175]);
add_block("simulink/Logic and Bit Operations/Relational Operator", path + "/q below threshold", "Operator", "<", "Position", [585 115 625 150]);
add_block("simulink/Ports & Subsystems/Out1", path + "/q image", "Port", "1", "Position", [680 88 710 102]);
add_block("simulink/Ports & Subsystems/Out1", path + "/quality reject", "Port", "2", "Position", [680 135 710 149]);
add_line(path, "Laplacian variance V/1", "divide Vref/1");
add_line(path, "divide Vref/1", "sharp clamp/1");
add_line(path, "RMS contrast C/1", "divide Cref/1");
add_line(path, "divide Cref/1", "contrast clamp/1");
add_line(path, "clip fraction/1", "divide Tclip/1");
add_line(path, "one/1", "one minus clipped/1");
add_line(path, "divide Tclip/1", "one minus clipped/2");
add_line(path, "one minus clipped/1", "exposure clamp/1");
add_line(path, "sharp clamp/1", "geometric product/1");
add_line(path, "contrast clamp/1", "geometric product/2");
add_line(path, "exposure clamp/1", "geometric product/3");
add_line(path, "geometric product/1", "cube root/1");
add_line(path, "cube root/1", "q image/1");
add_line(path, "cube root/1", "q below threshold/1");
add_line(path, "q min/1", "q below threshold/2");
add_line(path, "q below threshold/1", "quality reject/1");
end

function createMonitorCircuit(path)
add_block("simulink/Ports & Subsystems/Subsystem", path);
Simulink.SubSystem.deleteContents(path);
add_block("simulink/Ports & Subsystems/In1", path + "/score s", "Port", "1", "Position", [20 35 50 49]);
add_block("simulink/Ports & Subsystems/In1", path + "/delta", "Port", "2", "Position", [20 80 50 94]);
add_block("simulink/Ports & Subsystems/In1", path + "/margin min", "Port", "3", "Position", [20 125 50 139]);
add_block("simulink/Math Operations/Sum", path + "/s minus delta", "Inputs", "+-", "Position", [150 80 180 110]);
add_block("simulink/Math Operations/Abs", path + "/absolute margin", "Position", [230 80 280 110]);
add_block("simulink/Logic and Bit Operations/Relational Operator", path + "/margin reject", "Operator", "<", "Position", [345 105 390 140]);
add_block("simulink/Logic and Bit Operations/Relational Operator", path + "/score ge delta", "Operator", ">=", "Position", [155 10 200 45]);
outs = {"class positive", 1, 20; "decision margin", 2, 85; "margin rejection", 3, 125};
for k = 1:size(outs, 1)
    add_block("simulink/Ports & Subsystems/Out1", path + "/" + outs{k,1}, ...
        "Port", num2str(outs{k,2}), "Position", [540 outs{k,3} 570 outs{k,3}+14]);
end
add_line(path, "score s/1", "s minus delta/1");
add_line(path, "delta/1", "s minus delta/2");
add_line(path, "s minus delta/1", "absolute margin/1");
add_line(path, "absolute margin/1", "decision margin/1");
add_line(path, "absolute margin/1", "margin reject/1");
add_line(path, "margin min/1", "margin reject/2");
add_line(path, "margin reject/1", "margin rejection/1");
add_line(path, "score s/1", "score ge delta/1");
add_line(path, "delta/1", "score ge delta/2");
add_line(path, "score ge delta/1", "class positive/1", "autorouting", "on");
end

function setScript(blockPath, script)
root = sfroot;
chart = root.find("-isa", "Stateflow.EMChart", "Path", char(blockPath));
if isempty(chart)
    error("isr:buildPerceptionSpeedMIL:MissingEMChart", ...
        "Cannot find MATLAB Function block %s", blockPath);
end
chart.Script = script;
end

function annotate(model, position, text)
a = Simulink.Annotation(model, text);
a.Position = position;
a.FontName = "Arial";
a.FontSize = 10;
end
