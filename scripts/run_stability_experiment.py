"""Серия реальных экспериментов через работающий API. Ничего не запускает при импорте."""

import argparse
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from backend.app.stability_metrics import parse_split_csv


def api_request(base, path, body=None, raw=False):
    request = Request(base.rstrip('/') + path, data=None if body is None else json.dumps(body).encode('utf-8'),
                      headers={'Content-Type': 'application/json'}, method='GET' if body is None else 'POST')
    try:
        with urlopen(request, timeout=30) as response:
            data = response.read()
        return data if raw else json.loads(data)
    except HTTPError as exc:
        try: detail = json.loads(exc.read()).get('detail', str(exc))
        except (ValueError, OSError): detail = str(exc)
        raise RuntimeError(f'API {exc.code}: {detail}') from exc
    except URLError as exc:
        raise RuntimeError('Приложение недоступно. Запустите python -m backend.') from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset-id', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    parser.add_argument('--transforms', nargs='+', choices=['brightness','grayscale','blur','jpeg'], default=['brightness','grayscale','blur','jpeg'])
    parser.add_argument('--severities', nargs='+', type=int, choices=[1,2,3], default=[1,2,3])
    parser.add_argument('--top-k', type=int, default=8)
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--include-excluded', action='store_true')
    parser.add_argument('--timeout', type=int, default=1800, help='Ожидание каждого запуска, секунды')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--classifier-split', type=Path, help='CSV проверенных меток и разбиения train/test')
    args = parser.parse_args()
    if not 1 <= args.top_k <= 50 or not 1 <= args.repeats <= 10 or args.timeout < 1:
        parser.error('top-k: 1–50, repeats: 1–10, timeout: положительное число.')
    classification_rows = parse_split_csv(args.classifier_split.read_bytes()) if args.classifier_split else None
    root = f'/api/datasets/{args.dataset_id}'
    dataset = api_request(args.base_url, root)
    runs = api_request(args.base_url, root + '/analysis-runs?limit=100')
    source = next((r for r in runs if r['status']=='completed' and r['data_revision']==dataset['data_revision']),None)
    if source is None:
        parser.error('Сначала завершите обычный анализ текущих изображений.')
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output = args.output_dir or Path('outputs/stability') / timestamp
    output.mkdir(parents=True,exist_ok=True)
    manifest={'dataset_id':args.dataset_id,'data_revision':dataset['data_revision'],'labels_revision':dataset['labels_revision'],
              'source_run_id':source['id'],'started_at':timestamp,'runs':[]}
    image_ids=None
    def save():
        (output/'experiment.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    save()
    try:
        for repeat in range(1,args.repeats+1):
            for kind in dict.fromkeys(args.transforms):
                for severity in dict.fromkeys(args.severities):
                    run=api_request(args.base_url,root+'/stability-runs',{'source_run_id':source['id'],'transform':kind,'severity':severity,'top_k':args.top_k,'include_excluded':args.include_excluded,'batch_size':8,'classification_rows':classification_rows})
                    entry={'repeat':repeat,'transform':kind,'severity':severity,'run_id':run['id'],'status':run['status']}
                    manifest['runs'].append(entry);save()
                    if (run['data_revision'],run['labels_revision'])!=(dataset['data_revision'],dataset['labels_revision']):
                        raise RuntimeError('Датасет изменился: серия остановлена, результаты разных редакций не объединяются.')
                    print(f'{kind}, степень {severity}, повтор {repeat}: {run["id"]}',flush=True)
                    deadline=time.monotonic()+args.timeout
                    while run['status'] in {'pending','running'}:
                        if time.monotonic()>deadline:
                            raise TimeoutError('Время ожидания истекло. Текущая задача может продолжать работу в приложении.')
                        time.sleep(2)
                        run=api_request(args.base_url,root+'/stability-runs/'+run['id'])
                    entry['status']=run['status'];save()
                    if run['status']!='completed':
                        raise RuntimeError(run.get('error_message') or 'Эксперимент завершился ошибкой.')
                    report=api_request(args.base_url,root+'/stability-runs/'+run['id']+'/report.json')
                    if report['metrics'].get('labels_changed_during_run'):
                        raise RuntimeError('Метки изменились во время обработки. Серия остановлена.')
                    if image_ids is None:image_ids=report['image_ids']
                    elif image_ids!=report['image_ids']:
                        raise RuntimeError('Состав изображений серии изменился. Результаты не объединяются.')
                    name=f'{kind}-{severity}-repeat-{repeat}'
                    (output/(name+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                    archive=api_request(args.base_url,root+'/stability-runs/'+run['id']+'/export',raw=True)
                    (output/(name+'.zip')).write_bytes(archive)
                    entry['metrics']=report['metrics'];save()
        rows=[['transform','severity','repeat','neighbor_retention','embedding_cosine','class_agreement_before','class_agreement_after','total_seconds','run_id','neighbor_retention_p10','trustworthiness_before','trustworthiness_after','silhouette_before','silhouette_after','balanced_accuracy_before','balanced_accuracy_after']]
        for entry in manifest['runs']:
            m=entry.get('metrics',{})
            rows.append([entry['transform'],entry['severity'],entry['repeat'],m.get('neighbor_retention'),m.get('embedding_cosine'),m.get('class_agreement_before'),m.get('class_agreement_after'),m.get('total_seconds'),entry['run_id'],m.get('neighbor_retention_p10'),m.get('geometry',{}).get('before',{}).get('trustworthiness'),m.get('geometry',{}).get('after',{}).get('trustworthiness'),m.get('geometry',{}).get('before',{}).get('silhouette'),m.get('geometry',{}).get('after',{}).get('silhouette'),m.get('classifier',{}).get('before',{}).get('balanced_accuracy'),m.get('classifier',{}).get('after',{}).get('balanced_accuracy')])
        stream=io.StringIO(newline='');csv.writer(stream).writerows(rows)
        (output/'summary.csv').write_text(stream.getvalue(),encoding='utf-8-sig')
        manifest['status']='completed';save()
        print(f'Результаты: {output.resolve()}',flush=True)
    except (RuntimeError,TimeoutError,KeyboardInterrupt) as exc:
        manifest['status']='interrupted';manifest['error']=str(exc);save()
        print(f'Серия остановлена. Уже полученные результаты сохранены: {output.resolve()}',flush=True)
        raise SystemExit(1) from exc


if __name__=='__main__':
    main()
