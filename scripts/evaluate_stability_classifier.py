"""Оценка одного классификатора до/после воздействия по экспортированному ZIP."""

import argparse
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from backend.app.stability_metrics import evaluate_classifier, parse_split_csv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--experiment-zip', required=True, type=Path)
    parser.add_argument('--labels-csv', required=True, type=Path, help='filename,true_label,split,source_group')
    parser.add_argument('--output', type=Path, default=Path('outputs/stability/classifier.json'))
    args = parser.parse_args()
    with ZipFile(args.experiment_zip) as archive:
        report = json.loads(archive.read('report.json'))
        before = np.load(io.BytesIO(archive.read('before.npy')), allow_pickle=False)
        after = np.load(io.BytesIO(archive.read('after.npy')), allow_pickle=False)
    rows = parse_split_csv(args.labels_csv.read_bytes())
    result = evaluate_classifier(before, after, report['points'], rows)
    result.update({'run_id': report['run_id'], 'transform': report['transform']})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Результаты: {args.output.resolve()}')


if __name__ == '__main__':
    main()
