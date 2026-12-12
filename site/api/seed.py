"""Idempotent seed: the 12 Millennium biology problems, wider aging biology, standing work,
the original LC evidence tasks (as audit tasks) and verified work imported from the standalone loop."""
import json
import os
from pathlib import Path

import engine
from sources_seed import seed_baseline_sources

OFFICIAL = 'https://millenniumproblems.bio/'
# Summaries are our paraphrases of the official problem statements. Weight = the 2026-11-26 ranking score / 5
# (research/millennium/RANKING.md); stewards can change weights in the admin area.
PROBLEMS = [
    ('mp-01', 1, 'Origins of life', 'Show a chemical system that emerges from simple components, inherits variation and grows, without supplied biological machinery.', 3.025),
    ('mp-02', 2, 'Cryopreservation', 'Preserve whole organs at low temperature and recover them with function: organ banking.', 4.35),
    ('mp-03', 3, 'The reverse translatase', 'An integrated system that reads an arbitrary peptide sequence and writes it into DNA.', 2.95),
    ('mp-04', 4, 'Improve Rubisco', 'Engineer a Rubisco that is markedly faster and/or more CO2-specific than natural enzymes.', 4.7),
    ('mp-05', 5, 'The quadruplet cell', 'A living cell that reads its genome with a four-base (quadruplet) genetic code.', 4.15),
    ('mp-06', 6, 'Somatic limb regeneration', 'Regrow a functional limb in a mammal, as salamanders do.', 3.95),
    ('mp-07', 7, 'Bacterial production of gene therapies', 'Produce functional gene-therapy vectors in bacteria instead of mammalian or insect cells.', 3.025),
    ('mp-08', 8, 'Programmable proteases', 'Proteases that can be designed to cut a chosen site in a folded endogenous protein, with proteome-wide specificity.', 4.25),
    ('mp-09', 9, 'Cell-penetrating protein binders', 'Protein binders that reach the cytosol and engage intracellular targets across cell types.', 3.575),
    ('mp-10', 10, 'Protein amplification chain reaction', 'Copy arbitrary peptides or proteins from monomers: a PCR for proteins.', 1.8),
    ('mp-11', 11, "5' polymerases", 'Polymerases that build nucleic acids in the opposite (3′→5′) direction, enabling a full reverse toolkit.', 3.2),
    ('mp-12', 12, 'New nitrogenases', 'Nitrogen-fixing enzymes that are unrelated to the known nitrogenase families.', 2.95),
]
AGING = ('aging', None, 'Aging biology', 'Understand and slow biological aging: mechanisms, biomarkers, interventions and the evidence behind them.', 4.0)
AGING_PROGRAMS = [
    ('aging-interventions', 'Evidence on longevity interventions', 'Establish what human and animal evidence actually shows for proposed longevity interventions, and design the studies that would settle open questions.'),
    ('aging-mechanisms', 'Mechanisms and biomarkers of aging', 'Generate and test hypotheses about causal mechanisms of aging and about biomarkers that track them.'),
    ('aging-wedges', 'Translational interventions & disease wedges', 'In-silico drug repurposing, causal human target prioritization, and off-patent combinations for high-burden age-related diseases and population health, advancing surviving candidates to lab-ready protocols.'),
]


def seed(c, tasks_dir=None, investigations=None):
    c.execute('BEGIN IMMEDIATE')
    seed_baseline_sources(c)
    for pid, number, title, summary, score in PROBLEMS + [AGING]:
        c.execute('INSERT OR IGNORE INTO problems(id,number,title,summary,source_url,weight,created_at) VALUES(?,?,?,?,?,?,?)',
                  (pid, number, title, summary, OFFICIAL if number else None, round(score / 5, 3), engine.now()))
        if number:
            c.execute('INSERT OR IGNORE INTO programs(id,problem_id,title,goal,created_at) VALUES(?,?,?,?,?)',
                      (f'{pid}-frontier', pid, f'Frontier: {title}', f'{summary} Make measurable, verifiable progress toward the organizers\' endpoint.', engine.now()))
    for prog, title, goal in AGING_PROGRAMS:
        c.execute('INSERT OR IGNORE INTO programs(id,problem_id,title,goal,created_at) VALUES(?,?,?,?,?)', (prog, 'aging', title, goal, engine.now()))
    if tasks_dir:
        for p in sorted(Path(tasks_dir).glob('lc-*.json')):
            t = json.loads(p.read_text())
            if t.get('status') != 'open':
                continue
            src = t['source']
            fields = '\n'.join(f'- {f}' for f in t['fields'])
            criteria = '\n'.join(f'- {a}' for a in t['acceptance_criteria'])
            engine.create_task(c, 'audit', 'aging-interventions', t['title'],
                               f'{t["question"]}\nClaim to check: {t.get("verdict_question", t["title"])}\nPrimary source: {src["title"]} (doi:{src["doi"]}).\n'
                               f'Record a finding, with its location, for each of:\n{fields}\nAcceptance criteria:\n{criteria}\n'
                               'Never infer human lifespan benefit from a biomarker, subgroup or animal result. No medical advice.',
                               inputs=[u for u in (src.get('primary_url'), src.get('alternate_primary_host'), f'https://doi.org/{src["doi"]}') if u],
                               slots=3, needed=3, created_by='seed', external_key=f'lc:{t["id"]}')
    if investigations and Path(investigations).exists():
        data = json.loads(Path(investigations).read_text())
        for inv in data['investigations']:
            if not inv['problem']:
                continue
            engine.create_node(c, f'{inv["problem"]}-frontier', 'investigation', inv['question'][:200], 'agent_verified',
                               dict(question=inv['question'], claim=inv['claim'], summary=inv['summary'], limitations=inv['limitations'],
                                    receipts=inv['receipts'], provenance='Imported from the standalone research loop: fresh executable check plus separate agent review; no human acceptance.',
                                    repository='https://github.com/longevidence/longevidence-challenge'),
                               actor='import', external_key=f'loop:{inv["key"]}')
        for gap in data['gaps']:
            if not gap['problem']:
                continue
            engine.create_node(c, f'{gap["problem"]}-frontier', 'gap', gap['title'][:200], 'open',
                               dict(question=gap['question'], missing_data=gap['missing_data'], minimum_design=gap['minimum_design'],
                                    supports=gap['supports'], refutes=gap['refutes'], provenance='Data gap accepted by the standalone research loop.'),
                               actor='import', external_key=f'loopgap:{gap["key"]}')
    if os.environ.get('LC_KB'):
        engine.create_task(c, 'catalogue', 'aging-mechanisms', 'Map aging research models and their evaluation data',
                           'Start from the knowledge graph. Identify public or closed models for measuring tissue aging. '
                           'Record the group, access, version, evaluation evidence and exact primary source location. '
                           'Compare existing claims and flag disagreements. Submit metadata only.',
                           external_key='knowledge:aging-models', created_by='seed')
    engine.replenish(c)
