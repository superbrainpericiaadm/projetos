// Catalogo estatico de automacoes disponiveis no portal v1.
// Cada automacao tem custo em creditos e plano minimo exigido.
'use strict';

const AUTOMATIONS = [
  {
    id: 'danilo-revisional',
    name: 'Danilo — Revisional de Financiamento de Veiculos',
    description:
      'Analisa contratos de financiamento de veiculos, identifica abusividades, calcula valores cobrados a maior e gera laudo pronto pra peticao revisional.',
    icon: 'car',
    cost_credits: 1,
    plans: ['mensal', 'pro', 'enterprise'],
    enabled: true,
  },
  {
    id: 'placeholder-pericia',
    name: 'Pericia Contabil (em breve)',
    description: 'Automacao em desenvolvimento. Aguarde proxima release.',
    icon: 'calculator',
    cost_credits: 1,
    plans: ['pro', 'enterprise'],
    enabled: false,
  },
];

function listForPlan(plan) {
  return AUTOMATIONS
    .filter((a) => a.plans.includes(plan))
    .map((a) => ({ ...a })); // copia defensiva
}

function getById(id) {
  return AUTOMATIONS.find((a) => a.id === id) || null;
}

module.exports = { AUTOMATIONS, listForPlan, getById };
