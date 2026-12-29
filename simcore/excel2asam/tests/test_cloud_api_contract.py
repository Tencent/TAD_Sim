from __future__ import annotations

import pandas as pd

from excel2asam.apis import task_generalized_pb2
from excel2asam.apis.cloud_api import CloudApi
from excel2asam.config import settings


def test_chunk_slices_are_positional_and_preserve_inclusive_contract() -> None:
    concrete = pd.DataFrame(
        {
            settings.sys.generalized.cols.funcid: ["Func1", "Func1", "Func2"],
            settings.sys.generalized.cols.logicid: ["Logic1", "Logic2", "Logic3"],
            settings.sys.l0.cols.concreteid: ["Concrete1", "Concrete2", "Concrete3"],
            settings.sys.generalized.cols.label: ["Label1", "Label2", "Label3"],
            settings.sys.generalized.cols.description: ["Desc1", "Desc2", "Desc3"],
            settings.sys.l0.cols.mapfile: ["Map1.xodr", "Map2.xodr", "Map2.xodr"],
            settings.sys.l0.cols.classify: ["Class1", "Class1", "Class2"],
        },
        index=[10, 20, 30],
    )
    invalids = pd.DataFrame(
        {
            settings.sys.generalized.cols.funcid: ["ErrFunc1", "ErrFunc2", "ErrFunc3"],
            settings.sys.generalized.cols.logicid: ["ErrLogic1", "ErrLogic2", "ErrLogic3"],
            settings.sys.l0.cols.concreteid: ["Err1", "Err2", "Err3"],
            settings.sys.l0.cols.reason: ["Reason1", "Reason2", "Reason3"],
            settings.sys.l0.cols.assessment: ["Assessment1", "Assessment2", "Assessment3"],
        },
        index=[100, 200, 300],
    )

    result = CloudApi().process_task_generalized_update(
        concrete,
        start=0,
        end=1,
        status=task_generalized_pb2.TASK_GENERALIZED_STATUS_FINISHED,
        invalids=invalids,
    )

    assert [item.concrete_name for item in result.concretes] == ["Concrete1", "Concrete2"]
    assert [item.concrete_name for item in result.unqualifieds] == ["Err1", "Err2"]
