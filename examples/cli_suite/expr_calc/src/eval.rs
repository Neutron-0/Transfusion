use crate::token::Token;

pub fn eval_tokens(tokens: &[Token]) -> Result<i64, String> {
    if tokens.is_empty() {
        return Err(String::from("empty expression"));
    }
    let mut pos: usize = 0;
    let val = parse_expr(tokens, &mut pos)?;
    if pos != tokens.len() {
        return Err(String::from("trailing token"));
    }
    Ok(val)
}

fn parse_expr(tokens: &[Token], pos: &mut usize) -> Result<i64, String> {
    let mut left = parse_term(tokens, pos)?;
    while *pos < tokens.len() {
        match tokens[*pos] {
            Token::Plus => {
                *pos += 1;
                let right = parse_term(tokens, pos)?;
                left = left
                    .checked_add(right)
                    .ok_or_else(|| String::from("integer overflow"))?;
            }
            Token::Minus => {
                *pos += 1;
                let right = parse_term(tokens, pos)?;
                left = left
                    .checked_sub(right)
                    .ok_or_else(|| String::from("integer overflow"))?;
            }
            _ => break,
        }
    }
    Ok(left)
}

fn parse_term(tokens: &[Token], pos: &mut usize) -> Result<i64, String> {
    let mut left = parse_factor(tokens, pos)?;
    while *pos < tokens.len() {
        match tokens[*pos] {
            Token::Star => {
                *pos += 1;
                let right = parse_factor(tokens, pos)?;
                left = left
                    .checked_mul(right)
                    .ok_or_else(|| String::from("integer overflow"))?;
            }
            Token::Slash => {
                *pos += 1;
                let right = parse_factor(tokens, pos)?;
                if right == 0 {
                    return Err(String::from("division by zero"));
                }
                left = left
                    .checked_div(right)
                    .ok_or_else(|| String::from("integer overflow"))?;
            }
            Token::Percent => {
                *pos += 1;
                let right = parse_factor(tokens, pos)?;
                if right == 0 {
                    return Err(String::from("division by zero"));
                }
                left = left
                    .checked_rem(right)
                    .ok_or_else(|| String::from("integer overflow"))?;
            }
            _ => break,
        }
    }
    Ok(left)
}

fn parse_factor(tokens: &[Token], pos: &mut usize) -> Result<i64, String> {
    if *pos >= tokens.len() {
        return Err(String::from("unexpected end of expression"));
    }
    match tokens[*pos] {
        Token::Num(n) => {
            *pos += 1;
            Ok(n)
        }
        Token::Minus => {
            *pos += 1;
            let v = parse_factor(tokens, pos)?;
            v.checked_neg()
                .ok_or_else(|| String::from("integer overflow"))
        }
        Token::Plus => {
            *pos += 1;
            parse_factor(tokens, pos)
        }
        Token::LParen => {
            *pos += 1;
            let v = parse_expr(tokens, pos)?;
            if *pos >= tokens.len() {
                return Err(String::from("missing closing parenthesis"));
            }
            match tokens[*pos] {
                Token::RParen => {
                    *pos += 1;
                    Ok(v)
                }
                _ => Err(String::from("missing closing parenthesis")),
            }
        }
        _ => Err(String::from("expected number or '('")),
    }
}
