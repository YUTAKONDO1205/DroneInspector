classdef TestDualConfigurationCampaign < matlab.unittest.TestCase
    methods (TestClassSetup)
        function addProjectPath(~)
            testsDir = fileparts(mfilename("fullpath"));
            addpath(fileparts(testsDir));
        end
    end

    methods (Test)
        function exactDualConfigurationTotals(testCase)
            matlabDir = fileparts(fileparts(mfilename("fullpath")));
            trialPath = fullfile(matlabDir,"results","fault_trials.csv");
            if ~isfile(trialPath)
                runFaultCampaign(fullfile(matlabDir,"results"),120,80);
            end
            t = readtable(trialPath,"TextType","string");
            testCase.verifyEqual(height(t),1200);
            testCase.verifyEqual(sort(unique(t.delta)),[0.30;0.50],"AbsTol",1e-12);
            faults = ["capture","storage","metadata","link_outage","queue_overflow"];
            for delta=[0.30 0.50]
                testCase.verifyEqual(sum(t.delta==delta),600);
                for fault=faults
                    testCase.verifyEqual(sum(t.delta==delta & t.fault==fault),120);
                end
            end
            testCase.verifyEqual(unique(t.margin_min(t.delta==0.30)),0.298584,"AbsTol",1e-12);
            testCase.verifyEqual(unique(t.margin_min(t.delta==0.50)),0.498244,"AbsTol",1e-12);
        end

        function auditAttemptsAndRetentionAreDistinct(testCase)
            matlabDir = fileparts(fileparts(mfilename("fullpath")));
            t = readtable(fullfile(matlabDir,"results","fault_trials.csv"),"TextType","string");
            testCase.verifyTrue(all(t.audit_attempts==t.consumed));
            testCase.verifyTrue(all(t.audit_image_retained<=t.audit_attempts));
            testCase.verifyTrue(all(t.audit_complete_retained<=t.audit_image_retained));
            testCase.verifyGreaterThan(sum(t.audit_attempts-t.audit_image_retained),0);
            testCase.verifyGreaterThan(sum(t.audit_image_retained-t.audit_complete_retained),0);
        end

        function pairedSeedsAndJsonAssertions(testCase)
            matlabDir = fileparts(fileparts(mfilename("fullpath")));
            t = readtable(fullfile(matlabDir,"results","fault_trials.csv"),"TextType","string");
            testCase.verifyEqual(sort(t.seed(t.delta==0.30)),sort(t.seed(t.delta==0.50)));
            report = jsondecode(fileread(fullfile(matlabDir,"results","fault_summary.json")));
            globalChecks = struct2cell(report.checks);
            testCase.verifyTrue(all(cellfun(@logical,globalChecks)));
            testCase.verifyEqual(numel(report.checksByConfiguration),2);
            for k=1:numel(report.checksByConfiguration)
                c = report.checksByConfiguration(k);
                testCase.verifyTrue(c.exactTrials);
                testCase.verifyTrue(c.exactTrialsPerFault);
                testCase.verifyTrue(c.auditAttemptsEqualConsumed);
                testCase.verifyTrue(c.retentionIsModeledSubset);
                testCase.verifyTrue(c.overflowExercised);
                testCase.verifyTrue(c.sameUidRetryInvariant);
                testCase.verifyTrue(c.duplicateTupleInvariant);
            end
            testCase.verifyEqual(string(report.execution_engine),"Simulink");
            testCase.verifyEqual(report.model_simulation_count,2);
            testCase.verifyEqual(report.model_outport_count,32);
            testCase.verifyEqual(report.stepwise_oracle_mismatches,0);
            testCase.verifyEqual(report.same_uid_retry_violations,0);
            testCase.verifyEqual(report.duplicate_tuple_mismatches,0);
            testCase.verifyEqual(report.model_output_rows, ...
                height(t)+sum(t.simulink_row_count));
            testCase.verifyTrue(all(t.result_origin== ...
                "Simulink SimulationOutput.yout root outports"));
            testCase.verifyTrue(isfile(report.evidence.stimulusCsv));
            testCase.verifyTrue(isfile(report.evidence.youtTraceCsv));
        end
    end
end
