
from __future__ import annotations
from dataclasses import dataclass, asdict
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import datetime, date, timezone
import textwrap
import json
import os
from typing import List, Dict, Optional

ARQUIVO_DADOS = "banco_dados.json"

# Configurações padrão do sistema
LIMITE_SAQUES_DIARIO_PADRAO = 3
LIMITE_VALOR_SAQUE_PADRAO = Decimal("500.00")
AGENCIA_PADRAO = "0001"


# -------------------- Utilidades --------------------

def agora_iso() -> str:
    """Data/hora local em ISO 8601."""
    return datetime.now().astimezone().isoformat()

def hoje() -> date:
    return datetime.now().date()

def d2(valor: Decimal) -> Decimal:
    """Arredonda para 2 casas decimais (padrão financeiro)."""
    return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def fmt(valor: Decimal) -> str:
    return f"R$ {d2(valor)}"

def ler_decimal(prompt: str) -> Decimal:
    while True:
        bruto = input(prompt).strip().replace(",", ".")
        try:
            val = Decimal(bruto)
            return d2(val)
        except (InvalidOperation, ValueError):
            print("@@@ Entrada inválida. Digite um número. Ex.: 100.00 @@@")

def ler_inteiro(prompt: str) -> int:
    while True:
        bruto = input(prompt).strip()
        if bruto.isdigit():
            return int(bruto)
        print("@@@ Entrada inválida. Digite um número inteiro. @@@")

def validar_cpf(cpf: str) -> bool:
    """Validação simples de CPF (11 dígitos + dígitos verificadores)."""
    cpf = "".join([c for c in cpf if c.isdigit()])
    if len(cpf) != 11 or cpf == cpf[0] * 11:
        return False

    def dv(digs: str) -> str:
        s = sum(int(d) * m for d, m in zip(digs, range(len(digs) + 1, 1, -1)))
        r = s % 11
        return "0" if r < 2 else str(11 - r)

    d1 = dv(cpf[:9])
    d2_ = dv(cpf[:9] + d1)
    return cpf[-2:] == d1 + d2_

def limpar_cpf(cpf: str) -> str:
    return "".join(c for c in cpf if c.isdigit())


# -------------------- Domínio --------------------

@dataclass
class Usuario:
    nome: str
    data_nascimento: str  # dd-mm-aaaa (mantido simples)
    cpf: str              # somente dígitos
    endereco: str

    @staticmethod
    def from_dict(d: Dict) -> "Usuario":
        return Usuario(**d)

@dataclass
class Transacao:
    tipo: str              # "DEPOSITO" | "SAQUE" | "TRANSF_ENV" | "TRANSF_REC"
    valor: str             # guardado como string Decimal (ex.: "100.50")
    data_hora: str         # ISO 8601
    descricao: str = ""

    @property
    def valor_decimal(self) -> Decimal:
        return Decimal(self.valor)

    @staticmethod
    def from_dict(d: Dict) -> "Transacao":
        return Transacao(**d)

@dataclass
class Conta:
    agencia: str
    numero_conta: int
    usuario_cpf: str
    saldo: str = "0.00"                 # como string para JSON seguro
    limite_valor_saque: str = str(LIMITE_VALOR_SAQUE_PADRAO)
    limite_saques_diario: int = LIMITE_SAQUES_DIARIO_PADRAO
    saques_hoje: int = 0
    data_referencia_saques: str = ""    # "YYYY-MM-DD"
    transacoes: List[Transacao] = None  # histórico

    def __post_init__(self):
        if self.transacoes is None:
            self.transacoes = []
        if not self.data_referencia_saques:
            self.data_referencia_saques = hoje().isoformat()

    # Helpers para lidar com Decimals corretamente
    @property
    def saldo_dec(self) -> Decimal:
        return Decimal(self.saldo)

    @saldo_dec.setter
    def saldo_dec(self, val: Decimal):
        self.saldo = str(d2(val))

    @property
    def limite_saque_dec(self) -> Decimal:
        return Decimal(self.limite_valor_saque)

    def resetar_contador_se_diaria_mudou(self):
        dia_atual = hoje().isoformat()
        if self.data_referencia_saques != dia_atual:
            self.data_referencia_saques = dia_atual
            self.saques_hoje = 0

    def registrar(self, tipo: str, valor: Decimal, descricao: str = ""):
        self.transacoes.append(
            Transacao(tipo=tipo, valor=str(d2(valor)), data_hora=agora_iso(), descricao=descricao)
        )

    @staticmethod
    def from_dict(d: Dict) -> "Conta":
        trans = [Transacao.from_dict(t) for t in d.get("transacoes", [])]
        d2_ = {**d, "transacoes": trans}
        return Conta(**d2_)


# -------------------- Banco (camada de serviço) --------------------

class Banco:
    def __init__(self):
        self.usuarios: List[Usuario] = []
        self.contas: List[Conta] = []
        self.conta_ativa: Optional[int] = None  # índice na lista self.contas

    # ---------- Persistência ----------
    def salvar(self, caminho=ARQUIVO_DADOS):
        data = {
            "usuarios": [asdict(u) for u in self.usuarios],
            "contas": [self._conta_to_dict(c) for c in self.contas],
            "conta_ativa": self.conta_ativa,
        }
        with open(caminho, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def carregar(self, caminho=ARQUIVO_DADOS):
        if not os.path.exists(caminho):
            return
        with open(caminho, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.usuarios = [Usuario.from_dict(u) for u in data.get("usuarios", [])]
        self.contas = [Conta.from_dict(c) for c in data.get("contas", [])]
        self.conta_ativa = data.get("conta_ativa", None)

    @staticmethod
    def _conta_to_dict(c: Conta) -> Dict:
        d = asdict(c)
        # Transações já estão como dict via asdict, ok
        return d

    # ---------- Usuários ----------
    def criar_usuario(self, nome: str, data_nascimento: str, cpf: str, endereco: str) -> bool:
        cpf = limpar_cpf(cpf)
        if not validar_cpf(cpf):
            print("@@@ CPF inválido. Verifique e tente novamente. @@@")
            return False
        if self.buscar_usuario_por_cpf(cpf):
            print("@@@ Já existe usuário com esse CPF. @@@")
            return False
        self.usuarios.append(Usuario(nome=nome, data_nascimento=data_nascimento, cpf=cpf, endereco=endereco))
        print("=== Usuário criado com sucesso! ===")
        return True

    def buscar_usuario_por_cpf(self, cpf: str) -> Optional[Usuario]:
        cpf = limpar_cpf(cpf)
        for u in self.usuarios:
            if u.cpf == cpf:
                return u
        return None

    # ---------- Contas ----------
    def proximo_numero_conta(self) -> int:
        return (max([c.numero_conta for c in self.contas], default=0) + 1)

    def criar_conta(self, cpf: str, agencia: str = AGENCIA_PADRAO) -> Optional[Conta]:
        usuario = self.buscar_usuario_por_cpf(cpf)
        if not usuario:
            print("@@@ Usuário não encontrado. @@@")
            return None
        conta = Conta(
            agencia=agencia,
            numero_conta=self.proximo_numero_conta(),
            usuario_cpf=usuario.cpf
        )
        self.contas.append(conta)
        print(f"=== Conta criada com sucesso! C/C {conta.numero_conta} ===")
        return conta

    def listar_contas(self):
        if not self.contas:
            print("\n@@@ Não há contas cadastradas. @@@")
            return
        for c in self.contas:
            usuario = self.buscar_usuario_por_cpf(c.usuario_cpf)
            titular = usuario.nome if usuario else "(desconhecido)"
            linha = f"""\
                Agência:\t{c.agencia}
                C/C:\t\t{c.numero_conta}
                Titular:\t{titular}
                Saldo:\t\t{fmt(c.saldo_dec)}
                Limite saque:\t{fmt(c.limite_saque_dec)} | Limite diário: {c.limite_saques_diario}
            """
            print("=" * 90)
            print(textwrap.dedent(linha))

    def selecionar_conta_ativa(self, numero_conta: int) -> bool:
        for idx, c in enumerate(self.contas):
            if c.numero_conta == numero_conta:
                self.conta_ativa = idx
                print(f"=== Conta ativa: {c.agencia}-{c.numero_conta} ===")
                return True
        print("@@@ Conta não encontrada. @@@")
        return False

    def obter_conta_ativa(self) -> Optional[Conta]:
        if self.conta_ativa is None:
            return None
        if 0 <= self.conta_ativa < len(self.contas):
            return self.contas[self.conta_ativa]
        return None

    # ---------- Operações ----------
    def depositar(self, conta: Conta, valor: Decimal):
        if valor <= 0:
            print("@@@ Operação falhou! Valor de depósito inválido. @@@")
            return
        conta.saldo_dec = conta.saldo_dec + valor
        conta.registrar("DEPOSITO", valor, "Depósito em conta")
        print(f"=== Depósito realizado! Saldo: {fmt(conta.saldo_dec)} ===")

    def sacar(self, conta: Conta, valor: Decimal):
        if valor <= 0:
            print("@@@ Operação falhou! Valor de saque inválido. @@@")
            return

        conta.resetar_contador_se_diaria_mudou()

        if valor > conta.saldo_dec:
            print("@@@ Operação falhou! Saldo insuficiente. @@@")
            return
        if valor > conta.limite_saque_dec:
            print("@@@ Operação falhou! Valor excede o limite por saque. @@@")
            return
        if conta.saques_hoje >= conta.limite_saques_diario:
            print("@@@ Operação falhou! Limite diário de saques atingido. @@@")
            return

        conta.saldo_dec = conta.saldo_dec - valor
        conta.saques_hoje += 1
        conta.registrar("SAQUE", valor, "Saque em dinheiro")
        print(f"=== Saque realizado! Saldo: {fmt(conta.saldo_dec)} (saques hoje: {conta.saques_hoje}/{conta.limite_saques_diario}) ===")

    def transferir(self, origem: Conta, destino: Conta, valor: Decimal):
        if valor <= 0:
            print("@@@ Valor inválido para transferência. @@@")
            return
        if origem is destino:
            print("@@@ Não é possível transferir para a mesma conta. @@@")
            return
        if valor > origem.saldo_dec:
            print("@@@ Saldo insuficiente para transferência. @@@")
            return

        origem.saldo_dec = origem.saldo_dec - valor
        destino.saldo_dec = destino.saldo_dec + valor

        origem.registrar("TRANSF_ENV", valor, f"Para {destino.agencia}-{destino.numero_conta}")
        destino.registrar("TRANSF_REC", valor, f"De {origem.agencia}-{origem.numero_conta}")

        print(f"=== Transferência concluída! Novo saldo: {fmt(origem.saldo_dec)} ===")

    def extrato(self, conta: Conta, ultimas: Optional[int] = None):
        print("\n================ EXTRATO ================")
        txs = conta.transacoes[-ultimas:] if ultimas else conta.transacoes
        if not txs:
            print("Não foram realizadas movimentações.")
        else:
            for t in txs:
                print(f"{t.data_hora}  {t.tipo:<11} {fmt(t.valor_decimal):>12}  {t.descricao}")
        print(f"\nSaldo atual:\t{fmt(conta.saldo_dec)}")
        print("=========================================")


# -------------------- Interface (CLI) --------------------

def menu(conta_label: str = "— sem conta ativa —"):
    cabecalho = f"Conta ativa: {conta_label}"
    menu_txt = f"""\n
    ================ MENU ================
    {cabecalho}
    [d]  Depositar
    [s]  Sacar
    [t]  Transferir
    [e]  Extrato
    [ac] Alternar conta ativa
    [nc] Nova conta
    [lc] Listar contas
    [nu] Novo usuário
    [q]  Sair
    => """
    return input(textwrap.dedent(menu_txt)).strip().lower()

def main():
    banco = Banco()
    banco.carregar()  # carrega se existir

    while True:
        conta = banco.obter_conta_ativa()
        conta_label = f"{conta.agencia}-{conta.numero_conta}" if conta else "— sem conta ativa —"
        opcao = menu(conta_label)

        if opcao == "d":
            if not conta:
                print("@@@ Selecione uma conta ativa antes. @@@")
                continue
            valor = ler_decimal("Informe o valor do depósito: ")
            banco.depositar(conta, valor)

        elif opcao == "s":
            if not conta:
                print("@@@ Selecione uma conta ativa antes. @@@")
                continue
            valor = ler_decimal("Informe o valor do saque: ")
            banco.sacar(conta, valor)

        elif opcao == "t":
            if not conta:
                print("@@@ Selecione uma conta ativa antes. @@@")
                continue
            numero = ler_inteiro("Informe o número da conta de destino: ")
            destino = next((c for c in banco.contas if c.numero_conta == numero), None)
            if not destino:
                print("@@@ Conta de destino não encontrada. @@@")
                continue
            valor = ler_decimal("Informe o valor da transferência: ")
            banco.transferir(conta, destino, valor)

        elif opcao == "e":
            if not conta:
                print("@@@ Selecione uma conta ativa antes. @@@")
                continue
            escolha = input("Extrato completo [Enter] ou últimas N transações (digite N): ").strip()
            ultimas = int(escolha) if escolha.isdigit() else None
            banco.extrato(conta, ultimas=ultimas)

        elif opcao == "ac":
            if not banco.contas:
                print("@@@ Não há contas para selecionar. Crie uma conta primeiro. @@@")
                continue
            banco.listar_contas()
            numero = ler_inteiro("Informe o número da conta a ativar: ")
            banco.selecionar_conta_ativa(numero)

        elif opcao == "nc":
            cpf = input("CPF do titular (somente números): ").strip()
            banco.criar_conta(cpf, AGENCIA_PADRAO)

        elif opcao == "lc":
            banco.listar_contas()

        elif opcao == "nu":
            cpf = input("Informe o CPF (somente números): ").strip()
            nome = input("Informe o nome completo: ").strip()
            data_nasc = input("Informe a data de nascimento (dd-mm-aaaa): ").strip()
            endereco = input("Informe o endereço (logradouro, nro - bairro - cidade/UF): ").strip()
            banco.criar_usuario(nome, data_nasc, cpf, endereco)

        elif opcao == "q":
            banco.salvar()
            print("Dados salvos. Saindo... Até mais!")
            break

        else:
            print("Operação inválida, por favor selecione novamente a operação desejada.")

if __name__ == "__main__":
    main()
